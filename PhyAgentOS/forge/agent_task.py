"""Durable PAOS AgentTask records over the existing Forge Gateway Tool API.

This module owns task-level facts only: which frozen Runtime/ToolSpec set a task
used, which Gateway invocation belongs to which task, and what the Gateway last
reported. It deliberately does not claim semantic task success from HTTP
acceptance, and it never resends an Action or Session start.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
from collections.abc import Awaitable, Callable, MutableSet, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from PhyAgentOS.forge.invocation import (
    check_invocation_id,
    read_invocation,
    response_data,
    tool_status_from_response,
)
from PhyAgentOS.forge.tool_binding import (
    BoundToolSpec,
    ForgeSkillBinding,
    ForgeSkillBindingError,
    ForgeSkillBindingResolver,
    ToolSemantics,
    assert_binding_runtime,
    task_scoped_binding,
    validate_bound_tool,
)
from PhyAgentOS.forge.tool_client import (
    ForgeAdmissionInterrupted,
    ForgeToolAPIError,
    ForgeToolAPITimeoutError,
    gateway_error_message,
    gateway_identity,
)

TOOL_STATUSES = frozenset(
    {
        "pending",
        "accepted",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "stopped",
        "unknown",
    }
)
REMOTE_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "stopped"})
TERMINAL_TOOL_STATUSES = REMOTE_TERMINAL_STATUSES


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AgentTaskError(RuntimeError):
    """An AgentTask operation violates its lifecycle or ownership contract."""


class AgentTaskBusyError(AgentTaskError):
    """The single non-terminal AgentTask slot is already occupied."""


class AgentTaskStatus(str, Enum):
    EXECUTING = "executing"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentTaskOutcome(str, Enum):
    """Tool-execution outcome; never a semantic user-goal verdict."""

    TOOL_EXECUTION_SUCCEEDED = "tool_execution_succeeded"
    TOOL_EXECUTION_FAILED = "tool_execution_failed"
    CANCELLED = "cancelled"


TERMINAL_TASK_STATUSES = frozenset(
    {AgentTaskStatus.SUCCEEDED, AgentTaskStatus.FAILED, AgentTaskStatus.CANCELLED}
)


class ToolExecutionRecord(BaseModel):
    """One task-owned Query call or one Gateway invocation reference."""

    model_config = ConfigDict(extra="forbid")

    version: Literal["forge_tool_execution_v1"] = "forge_tool_execution_v1"
    record_id: str
    tool_id: str
    semantics: Literal["query", "action", "session"]
    skill_binding_id: str | None = None
    tool_spec_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    caller_id: str
    host_caller_id: str | None = None
    ownership: Literal["task", "runtime", "shared"] = "task"
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal[
        "pending",
        "accepted",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "stopped",
        "unknown",
    ] = "pending"
    invocation_id: str | None = None
    attempt_id: str | None = None
    response: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    rejected_before_dispatch: bool = False
    # A durable intent can survive the writer. Only a matching reply confirms it.
    control_requested: bool = False
    control_confirmed: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("record_id", "tool_id")
    @classmethod
    def validate_identity(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or normalized in {".", ".."} or "/" in normalized or "\\" in normalized:
            raise ValueError("Tool execution identifiers must be non-empty and path-safe")
        return normalized

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_TOOL_STATUSES or (
            self.semantics == "query" and self.status == "unknown"
        )

    @property
    def task_owned_remote(self) -> bool:
        return self.semantics == "action" or (
            self.semantics == "session" and self.ownership == "task"
        )


class AgentTaskRecord(BaseModel):
    """PAOS task aggregate; never a second robot execution protocol."""

    model_config = ConfigDict(extra="forbid")

    version: Literal["forge_agent_task_v1"] = "forge_agent_task_v1"
    task_id: str
    task_description: str = Field(min_length=1)
    status: AgentTaskStatus = AgentTaskStatus.EXECUTING
    primary_skill_binding: ForgeSkillBinding
    execution_records: list[ToolExecutionRecord] = Field(default_factory=list)
    cancellation_requested: bool = False
    cleanup_errors: list[str] = Field(default_factory=list)
    outcome: AgentTaskOutcome | None = None
    origin_session_key: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    terminal_at: datetime | None = None

    @field_validator("task_id")
    @classmethod
    def validate_identity(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or normalized in {".", ".."} or "/" in normalized or "\\" in normalized:
            raise ValueError("AgentTask identifiers must be non-empty and path-safe")
        return normalized

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_TASK_STATUSES

    @property
    def binding_id(self) -> str:
        return self.primary_skill_binding.binding_id


class AgentTaskStore:
    """Transactional SQLite task journal enforcing one non-terminal task."""

    def __init__(self, workspace: str | Path, *, root: Path | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.root = (root or self.workspace / ".paos" / "agent_tasks").expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "tasks.sqlite3"
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._lock, self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS forge_agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS forge_agent_tasks_status_idx
                    ON forge_agent_tasks(status);
                CREATE TABLE IF NOT EXISTS forge_agent_task_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    FOREIGN KEY(task_id) REFERENCES forge_agent_tasks(task_id)
                );
                """
            )

    def create(self, record: AgentTaskRecord) -> AgentTaskRecord:
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = connection.execute(
                "SELECT task_id FROM forge_agent_tasks WHERE status NOT IN (?, ?, ?) LIMIT 1",
                tuple(item.value for item in TERMINAL_TASK_STATUSES),
            ).fetchone()
            if active is not None:
                raise AgentTaskBusyError(
                    f"AgentTask {active['task_id']} is still non-terminal. Resume its original "
                    "conversation or ask the operator to run paos skill reconcile <skill>."
                )
            # A locally failed task may still own a running remote operation.
            # Check the durable journal inside the slot reservation transaction.
            # A new Runtime generation has its own invocation namespace.
            for row in connection.execute(
                "SELECT record_json FROM forge_agent_tasks WHERE status = ?",
                (AgentTaskStatus.FAILED.value,),
            ):
                previous = AgentTaskRecord.model_validate_json(row["record_json"])
                if (
                    previous.primary_skill_binding.runtime_instance_id
                    != record.primary_skill_binding.runtime_instance_id
                ):
                    continue
                unresolved = [
                    item for item in previous.execution_records
                    if (item.task_owned_remote and not item.terminal)
                    or (item.semantics == "session" and item.status == "unknown")
                ]
                if unresolved:
                    guidance = (
                        "No invocation_id is available for polling. Ask the operator to verify device state."
                        if any(not item.invocation_id for item in unresolved)
                        else "Reconcile it in its original conversation before starting another task."
                    )
                    raise AgentTaskBusyError(
                        f"A previous task on this Runtime has unresolved remote execution. {guidance}"
                    )
            connection.execute(
                "INSERT INTO forge_agent_tasks"
                "(task_id, status, record_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    record.task_id,
                    record.status.value,
                    record.model_dump_json(),
                    record.created_at.isoformat(),
                    record.updated_at.isoformat(),
                ),
            )
            self._event(connection, record.task_id, "task_created", {})
            connection.commit()
        return record

    def get(self, task_id: str) -> AgentTaskRecord:
        with self._lock, self._connection() as connection:
            return self._get(connection, task_id)

    def update(
        self,
        task_id: str,
        mutate: Callable[[AgentTaskRecord], None],
        *,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> AgentTaskRecord:
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            record = self._get(connection, task_id)
            mutate(record)
            # Cancellation and the last observation may arrive in either order.
            # Settle atomically with the evidence, never on a stop acknowledgement.
            if (
                record.status == AgentTaskStatus.CANCELLING
                and record.cancellation_requested
                and not _pending_controls(record)
            ):
                record.status = _cancel_terminal_status(record)
                record.outcome = (
                    AgentTaskOutcome.CANCELLED
                    if record.status == AgentTaskStatus.CANCELLED
                    else AgentTaskOutcome.TOOL_EXECUTION_FAILED
                )
            record.updated_at = utc_now()
            if record.terminal and record.terminal_at is None:
                record.terminal_at = record.updated_at
            connection.execute(
                "UPDATE forge_agent_tasks SET status = ?, record_json = ?, updated_at = ? "
                "WHERE task_id = ?",
                (
                    record.status.value,
                    record.model_dump_json(),
                    record.updated_at.isoformat(),
                    task_id,
                ),
            )
            self._event(connection, task_id, event_type, payload or {})
            connection.commit()
            return record

    def retire_task(self, task_id: str) -> AgentTaskRecord:
        """Close the local slot after operator verification of a retired Runtime."""
        def retire(current: AgentTaskRecord) -> None:
            if current.terminal:
                raise AgentTaskError("Task is already terminal")
            current.status = AgentTaskStatus.FAILED
            current.outcome = AgentTaskOutcome.TOOL_EXECUTION_FAILED
            current.cleanup_errors.append("Operator retired Runtime. Remote state not inferred.")

        return self.update(task_id, retire, event_type="task_retired_by_operator")

    def active(self) -> AgentTaskRecord | None:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT record_json FROM forge_agent_tasks WHERE status NOT IN (?, ?, ?) "
                "ORDER BY created_at LIMIT 1",
                tuple(item.value for item in TERMINAL_TASK_STATUSES),
            ).fetchone()
        return None if row is None else AgentTaskRecord.model_validate_json(row["record_json"])

    def list_tasks(self) -> list[AgentTaskRecord]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT record_json FROM forge_agent_tasks ORDER BY created_at"
            ).fetchall()
        return [AgentTaskRecord.model_validate_json(row["record_json"]) for row in rows]

    def find_invocation(
        self, invocation_id: str
    ) -> tuple[AgentTaskRecord, ToolExecutionRecord] | None:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT record_json FROM forge_agent_tasks"
            ).fetchall()
        for row in rows:
            task = AgentTaskRecord.model_validate_json(row["record_json"])
            for record in task.execution_records:
                if record.invocation_id == invocation_id:
                    return task, record
        return None

    def bound_tasks(self, binding_ids: set[str]) -> list[AgentTaskRecord]:
        if not binding_ids:
            return []
        return [
            task
            for task in self.list_tasks()
            if task.primary_skill_binding.binding_id in binding_ids
        ]

    def has_event(self, task_id: str, event_type: str) -> bool:
        with self._lock, self._connection() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM forge_agent_task_events "
                    "WHERE task_id = ? AND event_type = ? LIMIT 1",
                    (task_id, event_type),
                ).fetchone()
                is not None
            )

    def events(self, task_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT event_type, created_at, payload_json FROM forge_agent_task_events "
                "WHERE task_id = ? ORDER BY event_id DESC LIMIT ?",
                (task_id, max(1, int(limit))),
            ).fetchall()
        return [
            {
                "event_type": row["event_type"],
                "created_at": row["created_at"],
                "payload": json.loads(row["payload_json"]),
            }
            for row in reversed(rows)
        ]

    @staticmethod
    def _get(connection: sqlite3.Connection, task_id: str) -> AgentTaskRecord:
        row = connection.execute(
            "SELECT record_json FROM forge_agent_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise AgentTaskError(f"AgentTask not found: {task_id}")
        return AgentTaskRecord.model_validate_json(row["record_json"])

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        task_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        connection.execute(
            "INSERT INTO forge_agent_task_events"
            "(task_id, event_type, created_at, payload_json) VALUES (?, ?, ?, ?)",
            (
                task_id,
                event_type,
                utc_now().isoformat(),
                json.dumps(payload, ensure_ascii=False, default=str),
            ),
        )


class AgentTaskCoordinator:
    """Aggregate task-owned Forge calls and their remote identities."""

    def __init__(
        self,
        *,
        workspace: str | Path,
        client: Any,
        runtime: Any | None = None,
        binding_resolver: ForgeSkillBindingResolver | None = None,
        store: AgentTaskStore | None = None,
        runtime_invocation_ids: MutableSet[str] | None = None,
        runtime_session_ids: MutableSet[str] | None = None,
        runtime_task_binding_ids: MutableSet[str] | None = None,
        control_guard: Callable[[], Awaitable[None]] | None = None,
        start_guard: Callable[[], None] | None = None,
    ) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.client = client
        self.runtime = runtime
        self.binding_resolver = binding_resolver
        if self.binding_resolver is None and runtime is not None:
            self.binding_resolver = ForgeSkillBindingResolver(runtime)
        self.store = store or AgentTaskStore(self.workspace)
        self.runtime_invocation_ids = runtime_invocation_ids
        self.runtime_session_ids = runtime_session_ids
        self.runtime_task_binding_ids = runtime_task_binding_ids
        self.control_guard = control_guard
        self.start_guard = start_guard
        self.last_reconciliation: Any | None = None

    async def create_task(
        self,
        task_description: str,
        *,
        binding: ForgeSkillBinding | None = None,
        binding_candidate: Any | None = None,
        runtime: Any | None = None,
        tool_ids: Sequence[str] | None = None,
        origin_session_key: str | None = None,
    ) -> AgentTaskRecord:
        """Create the single active task after freezing its Runtime/ToolSpec set."""
        description = task_description.strip()
        if not description:
            raise AgentTaskError("task_description must be a non-empty string")
        active_runtime = runtime if runtime is not None else self.runtime
        if active_runtime is not None:
            if self.runtime is None:
                self.runtime = active_runtime
            elif not _same_runtime(self.runtime, active_runtime):
                raise AgentTaskError(
                    "this AgentTask coordinator is already bound to another Forge Runtime"
                )
        resolver = self.binding_resolver
        if resolver is None and active_runtime is not None:
            resolver = ForgeSkillBindingResolver(active_runtime)
        task_id = f"task_{uuid4().hex[:16]}"
        supplied_binding = binding is not None
        if binding is None:
            if resolver is None:
                raise AgentTaskError(
                    "AgentTask creation requires a frozen Forge Skill binding"
                )
            if binding_candidate is not None:
                binding = await resolver.freeze(
                    binding_candidate,
                    task_id=task_id,
                    runtime=active_runtime,
                )
            elif tool_ids is not None:
                candidate = await resolver.preview(tool_ids, runtime=active_runtime)
                binding = await resolver.freeze(
                    candidate,
                    task_id=task_id,
                    runtime=active_runtime,
                )
            else:
                raise AgentTaskError(
                    "AgentTask creation requires a binding, binding candidate, or tool_ids"
                )
        elif active_runtime is not None:
            assert_binding_runtime(binding, active_runtime)
        if supplied_binding:
            binding = task_scoped_binding(binding, task_id)
        record = AgentTaskRecord(
            task_id=task_id,
            task_description=description,
            primary_skill_binding=binding,
            origin_session_key=origin_session_key,
        )
        self.store.create(record)
        if self.runtime_task_binding_ids is not None:
            self._tracker_add(
                self.runtime_task_binding_ids,
                binding.binding_id,
                task_id=task_id,
                label="Task binding",
            )
        return record

    def get_task(self, task_id: str) -> AgentTaskRecord:
        return self.store.get(task_id)

    async def invoke_query(
        self,
        task_id: str,
        tool_id: str,
        arguments: dict[str, Any],
        *,
        timeout_ms: int | None = None,
        host_caller_id: str | None = None,
    ) -> dict[str, Any]:
        task = self.store.get(task_id)
        tool = await self._require_binding_tool(task, tool_id, "query")
        record_id, caller = self._append_execution(
            task_id,
            tool_id,
            "query",
            arguments,
            tool=tool,
            host_caller_id=host_caller_id,
        )
        try:
            response = await self._client_for(task).invoke_query_tool(
                tool_id,
                arguments,
                caller_id=caller,
                timeout_ms=timeout_ms,
            )
        except asyncio.CancelledError:
            self._finish_execution(
                task_id,
                record_id,
                status="unknown",
                error={
                    "type": "CancelledError",
                    "message": (
                        "dispatch was cancelled before a Gateway response was "
                        "received; the remote state is unknown"
                    ),
                },
            )
            raise
        except Exception as exc:
            status = "unknown" if isinstance(exc, ForgeToolAPITimeoutError) else "failed"
            self._finish_execution(
                task_id,
                record_id,
                status=status,
                error={"type": type(exc).__name__, "message": str(exc)},
                rejected_before_dispatch=is_invoke_timeout_rejection(exc, timeout_ms),
            )
            raise
        status, error = _query_outcome(response)
        self._finish_execution(
            task_id,
            record_id,
            status=status,
            response=response,
            error=error,
        )
        return response

    async def start_action(
        self,
        task_id: str,
        tool_id: str,
        arguments: dict[str, Any],
        *,
        timeout_ms: int | None = None,
        host_caller_id: str | None = None,
    ) -> dict[str, Any]:
        task = self._require_executable(task_id)
        blocked = _blocked_actions(task)
        if blocked:
            raise AgentTaskError(_blocked_action_message(blocked))
        self._reject_identical_unknown_task_call(task, "action", tool_id, arguments)
        tool = await self._require_binding_tool(task, tool_id, "action")
        record_id, caller = self._append_execution(
            task_id,
            tool_id,
            "action",
            arguments,
            tool=tool,
            host_caller_id=host_caller_id,
        )
        invocation_id: str | None = None
        attempt_id: str | None = None
        try:
            response = await self._client_for(task).invoke_action(
                tool_id,
                arguments,
                caller_id=caller,
                timeout_ms=timeout_ms,
            )
            data = response_data(response)
            invocation_id = data.get("invocation_id")
            attempt_id = data.get("attempt_id")
            if not isinstance(invocation_id, str) or not invocation_id:
                raise AgentTaskError("Gateway Action response omitted invocation_id")
            if not isinstance(attempt_id, str) or not attempt_id:
                attempt_id = None
        except asyncio.CancelledError as exc:
            self._record_interrupted_start(
                task_id, record_id, exc, semantics="action", timeout_ms=timeout_ms
            )
            raise
        except Exception as exc:
            remote_invocation, remote_attempt = _remote_identity(exc)
            invocation_id = remote_invocation or invocation_id
            attempt_id = remote_attempt or attempt_id
            rejected = _rejected_before_dispatch(exc, timeout_ms=timeout_ms)
            self._finish_execution(
                task_id,
                record_id,
                status="failed" if rejected else "unknown",
                invocation_id=invocation_id,
                attempt_id=attempt_id,
                error={"type": type(exc).__name__, "message": str(exc)},
                rejected_before_dispatch=rejected,
            )
            if invocation_id and self.runtime_invocation_ids is not None:
                self._track_remote_identity(
                    task_id,
                    record_id,
                    invocation_id,
                    tracker=self.runtime_invocation_ids,
                    response={
                        "ok": False,
                        "error": {"type": type(exc).__name__, "message": str(exc)},
                    },
                    kind="Action",
                )
            raise

        def mutate(current: AgentTaskRecord) -> None:
            record = _task_execution(current, record_id)
            record.status = "accepted"
            record.invocation_id = invocation_id
            record.attempt_id = attempt_id
            record.response = response
            record.updated_at = utc_now()

        self.store.update(task_id, mutate, event_type="action_accepted")
        return self._track_remote_identity(
            task_id,
            record_id,
            invocation_id,
            tracker=self.runtime_invocation_ids,
            response=response,
            kind="Action",
        )

    def _observe_invocation(
        self,
        task_id: str,
        invocation_id: str,
        response: dict[str, Any],
        semantics: Literal["action", "session"],
    ) -> None:
        check_invocation_id(invocation_id, response)

        def mutate(current: AgentTaskRecord) -> None:
            self._assert_runtime(current)
            target = _owned_execution(current, invocation_id, semantics=semantics)
            status = tool_status_from_response(response, default=target.status)
            if target.terminal and status != target.status:
                raise AgentTaskError("Gateway observation conflicts with a terminal execution")
            target.status = status  # type: ignore[assignment]
            target.response = response
            target.updated_at = utc_now()

        task = self.store.update(task_id, mutate, event_type=f"{semantics}_observed")
        record = _owned_execution(task, invocation_id, semantics=semantics)
        if record.terminal:
            tracker = (
                self.runtime_invocation_ids if semantics == "action" else self.runtime_session_ids
            )
            if tracker is not None:
                self._release_tracker(
                    tracker, invocation_id, task_id=task_id, label=semantics.title()
                )
            self._release_binding_if_settled(task)

    def observe_action(
        self,
        task_id: str,
        invocation_id: str,
        response: dict[str, Any],
    ) -> None:
        self._observe_invocation(task_id, invocation_id, response, "action")

    async def read_action(
        self,
        task_id: str,
        invocation_id: str,
        *,
        result: bool = False,
    ) -> dict[str, Any]:
        task = self.store.get(task_id)
        _owned_execution(task, invocation_id, semantics="action")
        client = await self._verified_client(task)
        response = await read_invocation(client, invocation_id, result=result)
        self.observe_action(task_id, invocation_id, response)
        return response

    def require_action_invocation(
        self, task_id: str, invocation_id: str
    ) -> ToolExecutionRecord:
        return _owned_execution(
            self.store.get(task_id),
            invocation_id,
            semantics="action",
        )

    async def cancel_action(self, task_id: str, invocation_id: str) -> dict[str, Any]:
        record = self.require_action_invocation(task_id, invocation_id)
        return await self._request_control(task_id, record)

    async def start_session(
        self,
        task_id: str,
        tool_id: str,
        arguments: dict[str, Any],
        *,
        ownership: Literal["task", "shared"] = "task",
        host_caller_id: str | None = None,
    ) -> dict[str, Any]:
        if ownership not in {"task", "shared"}:
            raise AgentTaskError(
                "runtime-owned Sessions may only be created by their Runtime owner"
            )
        task = self._require_executable(task_id)
        self._reject_identical_unknown_task_call(task, "session", tool_id, arguments)
        tool = await self._require_binding_tool(task, tool_id, "session")
        record_id, caller = self._append_execution(
            task_id,
            tool_id,
            "session",
            arguments,
            tool=tool,
            ownership=ownership,
            host_caller_id=host_caller_id,
        )
        invocation_id: str | None = None
        attempt_id: str | None = None
        try:
            response = await self._client_for(task).start_session(
                tool_id,
                arguments,
                caller_id=caller,
            )
            data = response_data(response)
            invocation_id = data.get("invocation_id")
            attempt_id = data.get("attempt_id")
            if not isinstance(invocation_id, str) or not invocation_id:
                raise AgentTaskError("Gateway Session response omitted invocation_id")
            if not isinstance(attempt_id, str) or not attempt_id:
                attempt_id = None
        except asyncio.CancelledError as exc:
            self._record_interrupted_start(
                task_id, record_id, exc, semantics="session", timeout_ms=None
            )
            raise
        except Exception as exc:
            remote_invocation, remote_attempt = _remote_identity(exc)
            invocation_id = remote_invocation or invocation_id
            attempt_id = remote_attempt or attempt_id
            rejected = _rejected_before_dispatch(exc)
            self._finish_execution(
                task_id,
                record_id,
                status="failed" if rejected else "unknown",
                invocation_id=invocation_id,
                attempt_id=attempt_id,
                error={"type": type(exc).__name__, "message": str(exc)},
                rejected_before_dispatch=rejected,
            )
            if invocation_id and self.runtime_session_ids is not None:
                self._track_remote_identity(
                    task_id,
                    record_id,
                    invocation_id,
                    tracker=self.runtime_session_ids,
                    response={
                        "ok": False,
                        "error": {"type": type(exc).__name__, "message": str(exc)},
                    },
                    kind="Session",
                )
            raise

        def mutate(current: AgentTaskRecord) -> None:
            record = _task_execution(current, record_id)
            record.status = "accepted"
            record.invocation_id = invocation_id
            record.attempt_id = attempt_id
            record.response = response
            record.updated_at = utc_now()

        self.store.update(task_id, mutate, event_type="session_accepted")
        return self._track_remote_identity(
            task_id,
            record_id,
            invocation_id,
            tracker=self.runtime_session_ids,
            response=response,
            kind="Session",
        )

    def observe_session(
        self,
        task_id: str,
        invocation_id: str,
        response: dict[str, Any],
    ) -> None:
        self._observe_invocation(task_id, invocation_id, response, "session")

    async def read_session(
        self,
        task_id: str,
        invocation_id: str,
        *,
        result: bool = False,
    ) -> dict[str, Any]:
        task = self.store.get(task_id)
        _owned_execution(task, invocation_id, semantics="session")
        client = await self._verified_client(task)
        response = await read_invocation(client, invocation_id, result=result)
        self.observe_session(task_id, invocation_id, response)
        return response

    def require_session_invocation(
        self, task_id: str, invocation_id: str
    ) -> ToolExecutionRecord:
        return _owned_execution(
            self.store.get(task_id),
            invocation_id,
            semantics="session",
        )

    async def stop_session(self, task_id: str, invocation_id: str) -> dict[str, Any]:
        record = self.require_session_invocation(task_id, invocation_id)
        if record.ownership != "task":
            raise AgentTaskError(
                f"{record.ownership}-owned Session must be stopped by its Runtime owner"
            )
        return await self._request_control(task_id, record)

    async def _request_control(
        self, task_id: str, record: ToolExecutionRecord, *,
        poll: bool = False, retry_unconfirmed: bool = True,
    ) -> dict[str, Any]:
        from PhyAgentOS.skill_runtime.locking import SkillOperationBusyError, SkillOperationLock

        # Serialize across Host and operator processes without holding a SQLite
        # transaction over network I/O. The OS drops the lock on process exit.
        try:
            with SkillOperationLock(self.store.root, f"control-{task_id}"):
                current = _task_execution(self.store.get(task_id), record.record_id)
                return await self._control_locked(
                    task_id, current, poll=poll, retry_unconfirmed=retry_unconfirmed,
                )
        except SkillOperationBusyError as exc:
            if poll:
                return {}
            raise AgentTaskBusyError("Another control request is in progress") from exc

    async def _control_locked(
        self, task_id: str, record: ToolExecutionRecord, *,
        poll: bool, retry_unconfirmed: bool,
    ) -> dict[str, Any]:
        invocation_id = record.invocation_id
        if poll and record.terminal:
            return {}
        if not record.task_owned_remote or not invocation_id or record.terminal:
            raise AgentTaskError(f"Cannot stop {record.record_id} in state {record.status}")
        if record.control_confirmed and not poll:
            raise AgentTaskError("Control already requested. Poll status.")
        action = record.semantics == "action"
        event = "action_cancel" if action else "session_stop"
        client = await self._verified_client(self.store.get(task_id))

        # First control goes straight to the verified target. Only an existing
        # intent needs observation before deciding whether a retry is safe.
        if record.control_requested:
            observation = await read_invocation(client, invocation_id)
            if self.control_guard:
                await self.control_guard()
            self._observe_invocation(
                task_id, invocation_id, observation, "action" if action else "session"
            )
            data = response_data(observation)
            phase = str(data.get("phase") or data.get("state") or data.get("status")).lower()
            status = tool_status_from_response(observation, default="unknown")
            if (
                record.control_confirmed
                or status in REMOTE_TERMINAL_STATUSES
                or phase in {"stopping", "cancelling", "canceling", "completed"}
            ):
                if not poll:
                    raise AgentTaskError(f"Control not repeated. Gateway phase is {phase}. Poll status.")
                return observation
            if not retry_unconfirmed or phase not in {
                "accepted", "pending", "queued", "dispatching", "starting", "running"
            }:
                if not poll:
                    raise AgentTaskError("Unconfirmed control. Verify the invocation before retrying.")
                return observation
            # Revalidate after a potentially long status read.
            client = await self._verified_client(self.store.get(task_id))
        if self.control_guard:
            await self.control_guard()

        def reserve(current: AgentTaskRecord) -> None:
            item = _task_execution(current, record.record_id)
            if item.terminal or item.control_confirmed or item.invocation_id != invocation_id:
                raise AgentTaskError("Control already requested or execution settled. Poll status.")
            if (current.cancellation_requested or not action) and _pending_controls(current)[0] is not item:
                raise AgentTaskError("Wait for the dependent execution to finish first")
            item.control_requested = True

        self.store.update(
            task_id, reserve, event_type=f"{event}_intent", payload={"invocation_id": invocation_id}
        )
        try:
            response = await (
                client.cancel_invocation(invocation_id) if action
                else client.stop_session(invocation_id)
            )
            check_invocation_id(invocation_id, response)
        except (Exception, asyncio.CancelledError) as exc:
            self._record_control_error(
                task_id, record.record_id, exc, event_type=f"{event}_failed"
            )
            raise
        self._record_control_response(
            task_id, record.record_id, response, event_type=f"{event}_requested"
        )
        return response

    def _begin_cancellation(self, task_id: str, reason: str) -> AgentTaskRecord:
        def begin(current: AgentTaskRecord) -> None:
            self._assert_runtime(current)
            if current.terminal and not _pending_controls(current):
                return
            current.cancellation_requested = True
            if not current.terminal:
                current.status = AgentTaskStatus.CANCELLING

        # Stop accepting new work before the first network await.
        task = self.store.update(
            task_id, begin, event_type="task_cancel_requested", payload={"reason": reason}
        )
        self._release_binding_if_settled(task)
        return task

    async def _cancel_next(self, task: AgentTaskRecord) -> AgentTaskRecord:
        pending = _pending_controls(task)
        if pending and pending[0].invocation_id and not pending[0].control_confirmed:
            await self._request_control(task.task_id, pending[0])
        return self.store.get(task.task_id)

    async def cancel_task(self, task_id: str, *, reason: str = "agent_requested") -> AgentTaskRecord:
        """Request the next safe stop. Acknowledgement is not terminal evidence."""
        return await self._cancel_next(self._begin_cancellation(task_id, reason))

    async def cancel_and_wait(
        self, task_id: str, *, reason: str = "agent_requested", timeout_s: float = 5.0,
        retry_unconfirmed: bool = True,
    ) -> AgentTaskRecord:
        """Drain task-owned work in dependency order, retaining unresolved references."""
        task = self._begin_cancellation(task_id, reason)
        try:
            async with asyncio.timeout(timeout_s):
                while pending := _pending_controls(task):
                    target = pending[0]
                    if not target.invocation_id and target.status != "pending":
                        break
                    if self.control_guard:
                        await self.control_guard()
                    if target.invocation_id:
                        await self._request_control(
                            task_id, target, poll=True, retry_unconfirmed=retry_unconfirmed
                        )
                        task = self.store.get(task_id)
                        updated = _task_execution(task, target.record_id)
                        # Poll immediately after acknowledgement, then space out reads.
                        if updated.terminal or (updated.control_confirmed and not target.control_confirmed):
                            continue
                    await asyncio.sleep(0.2)
                    task = self.store.get(task_id)
        except TimeoutError:
            # The journal retains the cancellation for an explicit continuation.
            pass
        task = self.store.get(task_id)
        if not _pending_controls(task):
            self._assert_runtime(task)
            for tracker, value in self.pending_releases(task):
                try:
                    tracker.discard(value)
                    if value in tracker:
                        raise RuntimeError("reference still present")
                except Exception as exc:
                    raise AgentTaskError(f"Runtime release failed for {value}: {exc}") from exc
        return task

    def pending_releases(self, task: AgentTaskRecord) -> Iterator[tuple[MutableSet[str], str]]:
        """Retry local cleanup after a crash or failed write, preserving live shared sessions."""
        for item in task.execution_records:
            if not item.terminal or not item.invocation_id or item.semantics == "query":
                continue
            tracker = (
                self.runtime_session_ids if item.semantics == "session" else self.runtime_invocation_ids
            )
            if tracker is not None and item.invocation_id in tracker:
                yield tracker, item.invocation_id
        bindings = self.runtime_task_binding_ids
        if (
            task.terminal and bindings is not None and task.binding_id in bindings
            and all(item.semantics == "query" or item.terminal for item in task.execution_records)
        ):
            yield bindings, task.binding_id

    async def finalize_task(self, task_id: str) -> AgentTaskRecord:
        task = self.store.get(task_id)
        self._assert_runtime(task)
        if task.terminal:
            return task

        def mutate(current: AgentTaskRecord) -> None:
            # Only the transaction's current record can authorize finalization.
            # Unknown permits a local failure, never release of the remote guard.
            if current.terminal:
                return
            blocked = [
                item.invocation_id or item.record_id
                for item in current.execution_records
                if item.task_owned_remote and not item.terminal and item.status != "unknown"
            ]
            if blocked:
                raise AgentTaskError(
                    "cannot finalize while task-owned Action/Session invocation(s) are "
                    "non-terminal: " + ", ".join(blocked)
                )
            if not current.execution_records:
                raise AgentTaskError(
                    "cannot finalize an AgentTask without Tool executions"
                )
            if current.cancellation_requested:
                status = _cancel_terminal_status(current)
                outcome = (
                    AgentTaskOutcome.CANCELLED
                    if status == AgentTaskStatus.CANCELLED
                    else AgentTaskOutcome.TOOL_EXECUTION_FAILED
                )
            elif _execution_facts_succeeded(current):
                status = AgentTaskStatus.SUCCEEDED
                outcome = AgentTaskOutcome.TOOL_EXECUTION_SUCCEEDED
            else:
                status = AgentTaskStatus.FAILED
                outcome = AgentTaskOutcome.TOOL_EXECUTION_FAILED
            current.status = status
            current.outcome = outcome

        result = self.store.update(task_id, mutate, event_type="task_finalized")
        self._release_binding_if_settled(result)
        return self.store.get(task_id)

    async def reconcile_task(self, task_id: str) -> Any:
        """Repair one task's execution facts with read-only Gateway GETs."""
        from PhyAgentOS.forge.task_recovery import reconcile_tasks

        task = self.store.get(task_id)
        binding = task.primary_skill_binding
        report = await reconcile_tasks(
            tasks=self.store,
            client=self._client_for(task),
            task_ids=[task_id],
            invocation_ids=self.runtime_invocation_ids,
            session_ids=self.runtime_session_ids,
            task_binding_ids=self.runtime_task_binding_ids,
            expected_gateway_identity=_runtime_gateway_identity(self.runtime),
            gateway_url=binding.gateway_url,
            runtime_instance_id=_runtime_instance_id(self.runtime),
            skill_name=_runtime_skill_name(self.runtime),
            runtime_profile=_runtime_profile(self.runtime),
        )
        self.last_reconciliation = report
        return report

    async def reconcile_nonterminal(self) -> AgentTaskRecord | None:
        """Recover the active task after restart; never re-dispatch a POST."""
        task = self.store.active()
        if task is None:
            return None
        await self.reconcile_task(task.task_id)
        return self.store.get(task.task_id)

    async def reconcile_all(self) -> Any:
        """Reconcile every task whose binding belongs to this Runtime/Gateway."""
        from PhyAgentOS.forge.task_recovery import reconcile_tasks

        runtime = self.runtime
        gateway_url = _runtime_gateway_url(runtime) or getattr(self.client, "base_url", None)
        if not isinstance(gateway_url, str) or not gateway_url:
            raise AgentTaskError("AgentTask reconciliation requires a Gateway URL")
        report = await reconcile_tasks(
            tasks=self.store,
            client=self._client_for(None),
            invocation_ids=self.runtime_invocation_ids,
            session_ids=self.runtime_session_ids,
            task_binding_ids=self.runtime_task_binding_ids,
            expected_gateway_identity=_runtime_gateway_identity(runtime),
            gateway_url=gateway_url,
            runtime_instance_id=_runtime_instance_id(runtime),
            skill_name=_runtime_skill_name(runtime),
            runtime_profile=_runtime_profile(runtime),
        )
        self.last_reconciliation = report
        return report

    async def reconcile_owned(
        self,
        origin_session_key: str | None,
        *,
        allow_unowned_tasks: bool = False,
    ) -> Any:
        """Reconcile only tasks owned by one conversation.

        Runtime-level recovery remains available through ``reconcile_all`` for
        Host lifecycle work; model-facing tools must not read another
        conversation's task just because it shares the same Runtime.
        """
        from PhyAgentOS.forge.task_recovery import ReconciliationReport, reconcile_tasks

        task_ids = [
            task.task_id
            for task in self.store.list_tasks()
            if _task_owned_by(task, origin_session_key, allow_unowned_tasks)
        ]
        if not task_ids:
            return ReconciliationReport()
        runtime = self.runtime
        gateway_url = _runtime_gateway_url(runtime) or getattr(self.client, "base_url", None)
        if not isinstance(gateway_url, str) or not gateway_url:
            raise AgentTaskError("AgentTask reconciliation requires a Gateway URL")
        report = await reconcile_tasks(
            tasks=self.store,
            client=self._client_for(None),
            task_ids=task_ids,
            invocation_ids=self.runtime_invocation_ids,
            session_ids=self.runtime_session_ids,
            task_binding_ids=self.runtime_task_binding_ids,
            expected_gateway_identity=_runtime_gateway_identity(runtime),
            gateway_url=gateway_url,
            runtime_instance_id=_runtime_instance_id(runtime),
            skill_name=_runtime_skill_name(runtime),
            runtime_profile=_runtime_profile(runtime),
        )
        self.last_reconciliation = report
        return report

    def capabilities_summary(self) -> str:
        return (
            "Forge calls use one frozen Skill/Runtime binding. Query is read-only; Action "
            "acceptance is not completion; task-owned Sessions must be stopped before "
            "finalization; an unknown remote state is never resent. Finalization reports "
            "tool-execution outcome only, never semantic user-goal verification."
        )

    def _require_executable(self, task_id: str) -> AgentTaskRecord:
        task = self.store.get(task_id)
        if task.cancellation_requested or task.status != AgentTaskStatus.EXECUTING:
            raise AgentTaskError(
                f"AgentTask {task_id} is not accepting Tool calls: {task.status.value}"
            )
        return task

    def _reject_identical_unknown_task_call(
        self,
        task: AgentTaskRecord,
        semantics: Literal["action", "session"],
        tool_id: str,
        arguments: dict[str, Any],
    ) -> None:
        if any(
            item.semantics == semantics
            and item.tool_id == tool_id
            and item.arguments == arguments
            and item.status == "unknown"
            for item in task.execution_records
        ):
            raise AgentTaskError(
                f"an identical {semantics.title()} has unknown remote state; "
                "reconcile it instead of resending"
            )

    async def _require_binding_tool(
        self,
        task: AgentTaskRecord,
        tool_id: str,
        semantics: ToolSemantics,
    ) -> BoundToolSpec:
        binding = task.primary_skill_binding
        if binding is None:
            raise AgentTaskError("AgentTask has no frozen Forge Skill binding")
        try:
            tool = await validate_bound_tool(
                binding,
                tool_id,
                semantics,
                client=self._client_for(task),
            )
            await self._verified_client(task)
            return tool
        except ForgeSkillBindingError as exc:
            raise AgentTaskError(str(exc)) from exc

    def _append_execution(
        self,
        task_id: str,
        tool_id: str,
        semantics: Literal["query", "action", "session"],
        arguments: dict[str, Any],
        *,
        tool: BoundToolSpec,
        ownership: Literal["task", "runtime", "shared"] = "task",
        host_caller_id: str | None = None,
    ) -> tuple[str, str]:
        self._require_executable(task_id)
        record_id = f"tool_{uuid4().hex[:16]}"
        caller_id = f"paos:{task_id}:{record_id}"

        def mutate(current: AgentTaskRecord) -> None:
            if current.cancellation_requested or current.status != AgentTaskStatus.EXECUTING:
                raise AgentTaskError("task stopped accepting dispatch")
            # Binding verification can yield after approval. Check synchronously
            # at registration, never on a Query or an already recorded call.
            if semantics in {"action", "session"} and self.start_guard is not None:
                self.start_guard()
            if semantics == "action":
                blocked = _blocked_actions(current)
                if blocked:
                    raise AgentTaskError(_blocked_action_message(blocked))
            current.execution_records.append(
                ToolExecutionRecord(
                    record_id=record_id,
                    tool_id=tool_id,
                    semantics=semantics,
                    skill_binding_id=current.primary_skill_binding.binding_id,
                    tool_spec_sha256=tool.spec_sha256,
                    caller_id=caller_id,
                    host_caller_id=host_caller_id,
                    ownership=ownership,
                    arguments=dict(arguments),
                )
            )

        self.store.update(task_id, mutate, event_type=f"{semantics}_started")
        return record_id, caller_id

    def _finish_execution(
        self,
        task_id: str,
        record_id: str,
        *,
        status: str,
        invocation_id: str | None = None,
        attempt_id: str | None = None,
        response: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        rejected_before_dispatch: bool = False,
    ) -> None:
        def mutate(current: AgentTaskRecord) -> None:
            record = _task_execution(current, record_id)
            record.status = status  # type: ignore[assignment]
            record.invocation_id = invocation_id or record.invocation_id
            record.attempt_id = attempt_id or record.attempt_id
            record.response = response
            record.error = error
            record.rejected_before_dispatch = rejected_before_dispatch
            record.updated_at = utc_now()

        self.store.update(task_id, mutate, event_type="tool_execution_finished")

    def _record_interrupted_start(
        self, task_id: str, record_id: str, exc: asyncio.CancelledError,
        *, semantics: str, timeout_ms: int | None,
    ) -> None:
        admission = exc if isinstance(exc, ForgeAdmissionInterrupted) else None
        response = admission.response if admission else None
        error = admission.error if admission else None
        rejected = bool(admission and admission.before_post) or (
            error is not None and _rejected_before_dispatch(error, timeout_ms=timeout_ms)
        )
        invocation_id, attempt_id = _remote_identity(response or error)
        self._finish_execution(
            task_id, record_id,
            status="failed" if rejected else "accepted" if response and invocation_id else "unknown",
            invocation_id=invocation_id, attempt_id=attempt_id, response=response,
            rejected_before_dispatch=rejected,
            error={"type": "CancelledError", "message": str(error or exc)},
        )
        if invocation_id:
            tracker = self.runtime_session_ids if semantics == "session" else self.runtime_invocation_ids
            if tracker is not None:
                self._tracker_add(tracker, invocation_id, task_id=task_id, label=semantics)

    def _track_remote_identity(
        self,
        task_id: str,
        record_id: str,
        invocation_id: str,
        *,
        tracker: MutableSet[str] | None,
        response: dict[str, Any],
        kind: str,
    ) -> dict[str, Any]:
        if tracker is None:
            return response
        try:
            tracker.add(invocation_id)
            return response
        except Exception as exc:
            warning = (
                f"{kind} {invocation_id} was accepted but Runtime tracking failed: "
                f"{type(exc).__name__}: {exc}"
            )
            enriched = dict(response)
            warnings = list(enriched.get("paos_warnings", []))
            warnings.append({"type": "local_tracking", "message": warning})
            enriched["paos_warnings"] = warnings

            def mutate(current: AgentTaskRecord) -> None:
                record = _task_execution(current, record_id)
                record.response = enriched
                record.updated_at = utc_now()
                current.cleanup_errors.append(warning)

            self.store.update(
                task_id,
                mutate,
                event_type="runtime_tracking_failed",
                payload={"invocation_id": invocation_id, "kind": kind.lower()},
            )
            return enriched

    def _tracker_add(
        self,
        tracker: MutableSet[str],
        value: str,
        *,
        task_id: str,
        label: str,
    ) -> None:
        try:
            tracker.add(value)
        except Exception as exc:
            warning = (
                f"{label} {value} was recorded but Runtime tracking failed: "
                f"{type(exc).__name__}: {exc}"
            )

            def mutate(current: AgentTaskRecord) -> None:
                current.cleanup_errors.append(warning)

            self.store.update(task_id, mutate, event_type="runtime_tracking_failed")

    def _release_tracker(
        self,
        tracker: MutableSet[str],
        value: str,
        *,
        task_id: str,
        label: str,
    ) -> None:
        try:
            tracker.discard(value)
        except Exception as exc:
            warning = (
                f"{label} {value} is terminal but Runtime release failed: "
                f"{type(exc).__name__}: {exc}"
            )

            def mutate(current: AgentTaskRecord) -> None:
                current.cleanup_errors.append(warning)

            self.store.update(task_id, mutate, event_type="runtime_release_failed")

    def _release_binding_if_settled(self, task: AgentTaskRecord) -> None:
        if (
            not task.terminal
            or self.runtime_task_binding_ids is None
            or any(
                item.semantics in {"action", "session"}
                and item.status not in REMOTE_TERMINAL_STATUSES
                for item in task.execution_records
            )
        ):
            return
        self._assert_runtime(task)
        self._release_tracker(
            self.runtime_task_binding_ids,
            task.primary_skill_binding.binding_id,
            task_id=task.task_id,
            label="Task binding",
        )

    def _record_control_response(
        self,
        task_id: str,
        record_id: str,
        response: dict[str, Any],
        *,
        event_type: str,
    ) -> None:
        def mutate(current: AgentTaskRecord) -> None:
            record = _task_execution(current, record_id)
            record.control_confirmed = True
            record.response = response
            record.updated_at = utc_now()

        self.store.update(task_id, mutate, event_type=event_type)

    def _record_control_error(
        self,
        task_id: str,
        record_id: str,
        error: BaseException,
        *,
        event_type: str,
    ) -> None:
        def mutate(current: AgentTaskRecord) -> None:
            record = _task_execution(current, record_id)
            # A lost reply cannot tell us whether the Gateway received control.
            # A later explicit retry requires fresh, live execution evidence.
            record.error = {"type": type(error).__name__, "message": str(error)}
            record.updated_at = utc_now()

        self.store.update(task_id, mutate, event_type=event_type)

    def _assert_runtime(self, task: AgentTaskRecord) -> None:
        if self.runtime is not None:
            assert_binding_runtime(task.primary_skill_binding, self.runtime)

    async def _verified_client(self, task: AgentTaskRecord) -> Any:
        """Verify the live Gateway independently of the cached Runtime snapshot."""
        client = self._client_for(task)
        expected = task.primary_skill_binding.gateway_identity
        if not expected:
            raise ForgeSkillBindingError("Cannot verify a task with no Gateway identity")
        if gateway_identity(await client.list_tools()) != expected:
            raise ForgeSkillBindingError("Gateway identity changed; task operation refused")
        self._assert_runtime(task)
        return client

    def _client_for(self, task: AgentTaskRecord | None) -> Any:
        if task is not None:
            self._assert_runtime(task)
        if self.runtime is not None:
            client = getattr(self.runtime, "client", None)
            if client is not None:
                return client
        return self.client


def _task_execution(task: AgentTaskRecord, record_id: str) -> ToolExecutionRecord:
    for record in task.execution_records:
        if record.record_id == record_id:
            return record
    raise AgentTaskError(f"Tool execution record not found: {record_id}")


def _blocked_actions(task: AgentTaskRecord) -> list[ToolExecutionRecord]:
    return [
        item
        for item in task.execution_records
        if item.semantics == "action"
        and item.status not in REMOTE_TERMINAL_STATUSES
    ]


def _blocked_action_message(blocked: list[ToolExecutionRecord]) -> str:
    if any(item.status == "unknown" and not item.invocation_id for item in blocked):
        return (
            "A previous Action has unknown remote state and no invocation_id. "
            "It cannot be polled or cancelled by record_id. Do not resubmit it. "
            "Ask the operator to verify device state."
        )
    labels = ", ".join(item.invocation_id or item.record_id for item in blocked)
    return (
        "a previous Action is still non-terminal or its remote state is unknown "
        f"({labels}); poll, cancel, or reconcile it before starting another Action"
    )


def _task_owned_by(
    task: AgentTaskRecord,
    origin_session_key: str | None,
    allow_unowned_tasks: bool,
) -> bool:
    if task.origin_session_key is None:
        return allow_unowned_tasks
    return (
        origin_session_key is not None
        and task.origin_session_key == origin_session_key
    )


def _owned_execution(
    task: AgentTaskRecord,
    invocation_id: str,
    *,
    semantics: Literal["action", "session"],
) -> ToolExecutionRecord:
    for record in task.execution_records:
        if record.invocation_id == invocation_id and record.semantics == semantics:
            return record
    raise AgentTaskError(
        f"{semantics.title()} invocation {invocation_id!r} does not belong to "
        f"AgentTask {task.task_id!r}"
    )


def _pending_controls(task: AgentTaskRecord) -> list[ToolExecutionRecord]:
    # Actions may consume resident services. Unwind task-owned sessions like
    # a stack (benchmark before policy), including unknowns without an ID.
    pending = [
        item for item in reversed(task.execution_records)
        if item.task_owned_remote and not item.terminal
    ]
    return sorted(pending, key=lambda item: item.semantics != "action")


def _cancel_terminal_status(task: AgentTaskRecord) -> AgentTaskStatus:
    owned = [item for item in task.execution_records if item.task_owned_remote]
    if not owned or all(
        item.status in {"cancelled", "stopped"} or item.rejected_before_dispatch
        for item in owned
    ):
        return AgentTaskStatus.CANCELLED
    return AgentTaskStatus.FAILED


def _execution_facts_succeeded(task: AgentTaskRecord) -> bool:
    executed = [item for item in task.execution_records if not item.rejected_before_dispatch]
    if not executed:
        return False
    return all(
        item.status == "succeeded"
        or (
            item.semantics == "session"
            and (
                (item.ownership == "task" and item.status == "stopped")
                or (
                    item.ownership in {"runtime", "shared"}
                    and item.status in {"accepted", "running", "succeeded", "stopped"}
                )
            )
        )
        for item in executed
    )


def _query_outcome(response: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    data = response_data(response)
    value = data.get("response", data)
    if not isinstance(value, dict):
        return "failed", {
            "type": "InvalidQueryResponse",
            "message": "Gateway Query response omitted a response object",
        }
    outcome = value.get("outcome")
    result = value.get("result")
    result_status = result.get("status") if isinstance(result, dict) else None
    if outcome == "completed" and result_status == "succeeded":
        return "succeeded", None
    return "failed", {
        "type": "QueryNotSuccessful",
        "message": (
            f"Query did not complete successfully: outcome={outcome!r}, "
            f"result.status={result_status!r}"
        ),
        "outcome": outcome,
        "result_status": result_status,
    }


def _remote_identity(exc: Exception | dict[str, Any] | None) -> tuple[str | None, str | None]:
    payload = exc if isinstance(exc, dict) else getattr(exc, "payload", None)
    data = response_data(payload) if isinstance(payload, dict) else {}
    invocation_id = data.get("invocation_id")
    attempt_id = data.get("attempt_id")
    return (
        invocation_id if isinstance(invocation_id, str) and invocation_id else None,
        attempt_id if isinstance(attempt_id, str) and attempt_id else None,
    )


def _has_remote_identity(exc: Exception) -> bool:
    payload = getattr(exc, "payload", None)
    if not isinstance(payload, dict):
        return False
    # Even an unexpected ID location rules out a safe retry. Only the normal
    # response envelope may establish ownership for polling and cancellation.
    return any(
        source.get(key) is not None
        for source in (payload, payload.get("data"), payload.get("error"))
        if isinstance(source, dict)
        for key in ("invocation_id", "attempt_id")
    )


def is_invoke_timeout_rejection(exc: Exception, timeout_ms: int | None) -> bool:
    """Recognize Gateway 1.1.4's uncoded deadline validation before admission."""
    if (
        not isinstance(exc, ForgeToolAPIError)
        or isinstance(exc, ForgeToolAPITimeoutError)
        or exc.status_code != 400
        or exc.error_code is not None
        or not exc.payload
        or exc.payload.get("ok") is True
        or _has_remote_identity(exc)
        or not isinstance(timeout_ms, int)
    ):
        return False
    # HTTP status alone cannot establish that no command was dispatched.
    message = gateway_error_message(exc.payload) or ""
    match = re.fullmatch(
        r"timeout_ms must not exceed configured tools\.invoke_timeout_ms maximum ([0-9]{1,20})",
        message.strip(),
    )
    return match is not None and timeout_ms > int(match[1])


_PRE_DISPATCH_REJECTION_CODES = frozenset(
    (
        "FORGE_TOOL_GATEWAY_BUSY",
        "FORGE_TOOL_ACTION_ADMISSION_REJECTED",
        "FORGE_TOOL_ENDPOINT_UNKNOWN",
        "FORGE_TOOL_OPERATION_NOT_FOUND",
        "FORGE_TOOL_ENDPOINT_UNAVAILABLE",
    )
)


def _rejected_before_dispatch(exc: Exception, *, timeout_ms: int | None = None) -> bool:
    if isinstance(exc, ForgeToolAPIError) and exc.before_dispatch:
        return True
    if isinstance(exc, ForgeToolAPITimeoutError):
        return False
    if getattr(exc, "error_code", None) in _PRE_DISPATCH_REJECTION_CODES:
        return not _has_remote_identity(exc)
    return is_invoke_timeout_rejection(exc, timeout_ms)


def _runtime_gateway_identity(runtime: Any | None) -> str | None:
    if runtime is None:
        return None
    identity = getattr(runtime, "gateway_identity", None)
    return identity if isinstance(identity, str) and identity else None


def _runtime_gateway_url(runtime: Any | None) -> str | None:
    if runtime is None:
        return None
    value = getattr(runtime, "gateway_url", None)
    return value if isinstance(value, str) and value else None


def _runtime_instance_id(runtime: Any | None) -> str | None:
    if runtime is None:
        return None
    value = getattr(runtime, "runtime_instance_id", None)
    return value if isinstance(value, str) and value else None


def _runtime_skill_name(runtime: Any | None) -> str | None:
    if runtime is None:
        return None
    value = getattr(runtime, "skill_name", None)
    return value if isinstance(value, str) and value else None


def _runtime_profile(runtime: Any | None) -> str | None:
    if runtime is None:
        return None
    value = getattr(runtime, "profile", None)
    return value if isinstance(value, str) and value else None


def _same_runtime(left: Any, right: Any) -> bool:
    if left is right:
        return True
    for name in ("skill_name", "skill_version", "runtime_instance_id", "gateway_url"):
        if getattr(left, name, None) != getattr(right, name, None):
            return False
    if getattr(left, "profile", None) != getattr(right, "profile", None):
        return False
    return getattr(left, "gateway_identity", None) == getattr(
        right, "gateway_identity", None
    )


__all__ = [
    "AgentTaskBusyError",
    "AgentTaskCoordinator",
    "AgentTaskError",
    "AgentTaskOutcome",
    "AgentTaskRecord",
    "AgentTaskStatus",
    "AgentTaskStore",
    "REMOTE_TERMINAL_STATUSES",
    "TERMINAL_TASK_STATUSES",
    "TERMINAL_TOOL_STATUSES",
    "TOOL_STATUSES",
    "ToolExecutionRecord",
    "is_invoke_timeout_rejection",
    "tool_status_from_response",
    "utc_now",
]
