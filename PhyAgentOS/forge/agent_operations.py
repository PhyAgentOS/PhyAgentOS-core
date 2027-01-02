"""Model-facing tool surface for task-bound Forge Query, Action, and Session.

The operations object is the one Forge toolset a PAOS conversation can expose.
It delegates every Gateway call to ``ForgeToolClient`` through
``AgentTaskCoordinator``; it does not implement a second Gateway client and it
does not let a model call an Action or Session without a frozen task binding.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, MutableSet, Sequence

from PhyAgentOS.forge.agent_task import (
    AgentTaskCoordinator,
    AgentTaskError,
    AgentTaskOutcome,
    AgentTaskRecord,
    AgentTaskStatus,
    AgentTaskStore,
    ToolExecutionRecord,
    is_invoke_timeout_rejection,
)
from PhyAgentOS.forge.agent_tools import ForgeToolResult
from PhyAgentOS.forge.task_recovery import ReconciliationReport
from PhyAgentOS.forge.tool_binding import (
    ForgeSkillBinding,
    ForgeSkillBindingCandidate,
    ForgeSkillBindingError,
    ForgeSkillBindingResolver,
    assert_binding_runtime,
)
from PhyAgentOS.forge.tool_client import (
    ForgeToolAPIError,
    ForgeToolAPITimeoutError,
)

# Host-side bounded observation after an Action is admitted. This is separate
# from the Gateway ``timeout_ms`` invoke hint forwarded on the POST: exhausting
# this observation window returns pending evidence and never cancels or
# re-dispatches the Action.
DEFAULT_ACTION_OBSERVATION_TIMEOUT_S = 2.0
DEFAULT_ACTION_OBSERVATION_POLL_INTERVAL_S = 0.2


@dataclass(frozen=True)
class ForgeOperationTool:
    """One model tool declaration plus the operation it dispatches."""

    name: str
    description: str
    parameters: dict[str, Any]
    operation: str

    def declaration(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ForgeApprovalRequiredError(RuntimeError):
    """Physical dispatch needs a Host approval channel outside the model."""


class ForgeApprovalDeniedError(RuntimeError):
    """The Host approval channel denied or failed the physical dispatch."""


class ForgeStartSupersededError(ForgeApprovalDeniedError):
    """A user message invalidated this proposal before registration."""


@dataclass(frozen=True)
class ForgeMutationApprovalRequest:
    """The exact frozen target a Host approval channel is asked to approve."""

    action: Literal["start_action", "start_session"]
    task_id: str
    tool_id: str
    arguments: dict[str, Any]
    caller_id: str
    origin_session_key: str | None
    binding_id: str
    tool_spec_sha256: str
    runtime_instance_id: str
    gateway_identity: str | None
    ownership: str | None = None


ApprovalHandler = Callable[[ForgeMutationApprovalRequest], Any]


class ForgeAgentOperations:
    """The task-bound Forge toolset for one live Agent conversation."""

    def __init__(
        self,
        coordinator: AgentTaskCoordinator,
        *,
        runtime: Any | None = None,
        tool_ids: Sequence[str] | None = None,
        binding: ForgeSkillBinding | None = None,
        binding_candidate: ForgeSkillBindingCandidate | None = None,
        origin_session_key: str | None = None,
        allow_unowned_tasks: bool = False,
        approval: ApprovalHandler | None = None,
        action_observation_timeout_s: float | None = None,
        action_observation_poll_interval_s: float | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.runtime = runtime if runtime is not None else coordinator.runtime
        self.binding = binding
        self.binding_candidate = binding_candidate
        self.origin_session_key = origin_session_key
        self.allow_unowned_tasks = allow_unowned_tasks
        self.approval = approval
        timeout_s = (
            DEFAULT_ACTION_OBSERVATION_TIMEOUT_S
            if action_observation_timeout_s is None
            else float(action_observation_timeout_s)
        )
        poll_interval_s = (
            DEFAULT_ACTION_OBSERVATION_POLL_INTERVAL_S
            if action_observation_poll_interval_s is None
            else float(action_observation_poll_interval_s)
        )
        if isinstance(action_observation_timeout_s, bool) or timeout_s < 0:
            raise ValueError("action_observation_timeout_s must be non-negative")
        if isinstance(action_observation_poll_interval_s, bool) or poll_interval_s <= 0:
            raise ValueError("action_observation_poll_interval_s must be positive")
        self.action_observation_timeout_s = timeout_s
        self.action_observation_poll_interval_s = poll_interval_s
        ids = (
            binding.tool_ids
            if binding is not None
            else binding_candidate.tool_ids
            if binding_candidate is not None
            else tuple(tool_ids or ())
        )
        self.tool_ids = tuple(ids)
        self.client = (
            getattr(self.runtime, "client", None)
            if self.runtime is not None
            else None
        ) or coordinator.client
        self._tools = tuple(
            _build_tools(self.tool_ids, include_mutations=approval is not None)
        )

    @property
    def tools(self) -> tuple[ForgeOperationTool, ...]:
        return self._tools

    @property
    def declarations(self) -> tuple[dict[str, Any], ...]:
        """All model declarations, shaped like the Host's other tool providers."""
        return tuple(tool.declaration() for tool in self._tools)

    @property
    def context_text(self) -> str:
        """Model-facing context that the Host must include with declarations."""
        owner = self.origin_session_key or "no conversation owner"
        if self.approval is None:
            approval = (
                "Host approval is unavailable, so physical Action/Session start tools "
                "are not exposed and cannot be dispatched."
            )
        else:
            approval = (
                "Physical Action/Session start requires Host approval outside the "
                "model; model arguments can never grant approval. Approval is bound "
                "to the task binding, ToolSpec hash and Runtime instance; any change "
                "before dispatch is refused."
            )
        return (
            f"Forge task tools are bound to conversation {owner!r}. Tasks owned by "
            "another conversation are rejected. "
            "forge_task_finalize reports tool-execution outcome only: no semantic "
            "verifier is configured, so it is not proof that the user's goal was "
            "achieved. Action acceptance, cancellation acceptance, and timeouts are "
            "not completion or proof that motion stopped. Action start performs a "
            "bounded asynchronous observation after admission and returns terminal "
            "evidence directly when it becomes available; otherwise it returns "
            "pending evidence with the invocation_id. Start task-owned services before their "
            "consumers. For benchmarks, wait for the benchmark Session to finish, read its "
            "terminal result and result_file, then stop its task-owned policy Session and "
            f"finalize the task. Stop requests may take effect at episode boundaries. {approval}"
        )

    def get(self, model_name: str) -> ForgeOperationTool | None:
        return next((tool for tool in self._tools if tool.name == model_name), None)

    def has_tool(self, model_name: str) -> bool:
        return self.get(model_name) is not None

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        """Name-based alias used by Host tool providers."""
        return await self.invoke(name, arguments, caller_id=caller_id)

    async def invoke(
        self,
        tool: ForgeOperationTool | str,
        arguments: dict[str, Any],
        *,
        caller_id: str | None = None,
    ) -> ForgeToolResult:
        """Dispatch one model tool call and return model-readable content."""
        selected = self.get(tool) if isinstance(tool, str) else tool
        name = tool if isinstance(tool, str) else getattr(tool, "name", "unknown")
        if selected is None or selected not in self._tools:
            return _result(
                f"Tool {name!r} is not available in this Forge task toolset.",
                is_error=True,
                error="tool_not_available",
                tool=name,
            )
        if not isinstance(caller_id, str) or not caller_id.strip():
            return _result(
                "A non-empty caller_id from the Host is required for this Forge call.",
                is_error=True,
                error="invalid_caller_id",
                tool=selected.name,
            )
        if not isinstance(arguments, dict):
            return _result(
                "Tool arguments must be a JSON object.",
                is_error=True,
                error="invalid_arguments",
                tool=selected.name,
            )
        caller = caller_id.strip()
        try:
            result = await self._dispatch(selected.operation, arguments, caller)
        except Exception as exc:  # noqa: BLE001 - every failure becomes one tool result
            result = _error_result(
                selected,
                arguments,
                exc,
                task_loader=self._owned_task,
            )
        if isinstance(result.details, dict):
            result.details.setdefault("caller_id", caller)
        return result

    async def reconcile(self) -> ReconciliationReport:
        """Recover this conversation's task facts; never re-sends a POST."""
        return await self.coordinator.reconcile_owned(
            self.origin_session_key,
            allow_unowned_tasks=self.allow_unowned_tasks,
        )

    async def close(self) -> None:
        client = self.client
        if client is not None:
            await client.close()

    async def _dispatch(
        self, operation: str, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        handler = getattr(self, f"_op_{operation}")
        return await handler(arguments, caller_id)

    def _owned_task(self, task_id: str) -> AgentTaskRecord:
        task = self.coordinator.get_task(task_id)
        if task.origin_session_key is None:
            if self.allow_unowned_tasks:
                return task
            raise AgentTaskError(
                "AgentTask has no conversation owner; explicit unowned-task policy "
                "is required"
            )
        if self.origin_session_key is None:
            raise AgentTaskError(
                "this Forge toolset is not bound to a conversation and cannot access "
                "an owned AgentTask"
            )
        if task.origin_session_key != self.origin_session_key:
            raise AgentTaskError("AgentTask belongs to another conversation")
        return task

    async def _require_approval(
        self,
        action: Literal["start_action", "start_session"],
        *,
        task: AgentTaskRecord,
        tool_id: str,
        arguments: dict[str, Any],
        caller_id: str,
        ownership: str | None = None,
    ) -> ForgeMutationApprovalRequest:
        semantics = "action" if action == "start_action" else "session"
        binding = task.primary_skill_binding
        bound = binding.tool(tool_id)
        if bound is None:
            raise AgentTaskError(
                f"Forge Tool {tool_id!r} is not in the task's Skill allowlist"
            )
        if bound.semantics != semantics:
            raise AgentTaskError(
                f"Forge Tool {tool_id!r} is {bound.semantics}, not {semantics}"
            )
        runtime_instance_id = getattr(self.runtime, "runtime_instance_id", None)
        if not isinstance(runtime_instance_id, str) or not runtime_instance_id:
            raise AgentTaskError(
                "a live Runtime instance identity is required before approval"
            )
        gateway_identity = getattr(self.runtime, "gateway_identity", None)
        if self.approval is None:
            raise ForgeApprovalRequiredError(
                "Host approval is required before dispatching a physical Action or "
                "Session; the model cannot authorize itself"
            )
        request = ForgeMutationApprovalRequest(
            action=action,
            task_id=task.task_id,
            tool_id=tool_id,
            arguments=dict(arguments),
            caller_id=caller_id,
            origin_session_key=self.origin_session_key,
            binding_id=binding.binding_id,
            tool_spec_sha256=bound.spec_sha256,
            runtime_instance_id=runtime_instance_id,
            gateway_identity=(
                gateway_identity if isinstance(gateway_identity, str) else None
            ),
            ownership=ownership,
        )
        try:
            decision = self.approval(request)
            if inspect.isawaitable(decision):
                decision = await decision
        except ForgeStartSupersededError:
            raise
        except Exception as exc:
            raise ForgeApprovalDeniedError(
                f"Host approval failed before physical dispatch: {type(exc).__name__}: {exc}"
            ) from exc
        approved = getattr(decision, "approved", decision)
        if approved is not True:
            reason = getattr(decision, "reason", "") or "denied by Host"
            raise ForgeApprovalDeniedError(
                f"Host approval denied for {action}: {reason}"
            )
        return request

    def _assert_approval_unchanged(self, request: ForgeMutationApprovalRequest) -> None:
        """Refuse dispatch if the frozen task target or Runtime moved during approval."""
        task = self._owned_task(request.task_id)
        binding = task.primary_skill_binding
        bound = binding.tool(request.tool_id)
        semantics = "action" if request.action == "start_action" else "session"
        if (
            binding.binding_id != request.binding_id
            or bound is None
            or bound.spec_sha256 != request.tool_spec_sha256
            or bound.semantics != semantics
        ):
            raise ForgeApprovalDeniedError(
                "AgentTask Forge binding or ToolSpec changed after Host approval; "
                "dispatch refused"
            )
        if getattr(self.runtime, "runtime_instance_id", None) != request.runtime_instance_id:
            raise ForgeApprovalDeniedError(
                "Forge Runtime instance changed after Host approval; dispatch refused"
            )
        if getattr(self.runtime, "gateway_identity", None) != request.gateway_identity:
            raise ForgeApprovalDeniedError(
                "Forge Gateway identity changed after Host approval; dispatch refused"
            )

    async def _op_tool_context(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        tool_id = _required_str(arguments, "tool_id")
        spec_response = await self.client.get_tool(tool_id)
        context_response = await self.client.get_tool_context(tool_id)
        spec = spec_response.get("data")
        context = context_response.get("data")
        if not isinstance(spec, dict) or not isinstance(context, dict):
            raise ForgeToolAPIError(
                f"Forge Tool {tool_id!r} returned an invalid ToolSpec or context"
            )
        ready = context.get("ready") is True and context.get("binding_error") is None
        text = (
            f"Forge Tool {tool_id} is ready.\n{_json({'tool': spec, 'context': context})}"
            if ready
            else (
                f"Forge Tool {tool_id} is not ready; do not invoke it.\n"
                f"{_json({'tool': spec, 'context': context})}"
            )
        )
        return _result(
            text,
            is_error=not ready,
            tool_id=tool_id,
            ready=ready,
            tool=spec,
            context=context,
        )

    async def _op_task_create(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        if self.origin_session_key is None and not self.allow_unowned_tasks:
            raise AgentTaskError(
                "creating an AgentTask requires a conversation origin_session_key "
                "or an explicit unowned-task policy"
            )
        description = _required_str(arguments, "task_description")
        task = await self.coordinator.create_task(
            description,
            binding=self.binding,
            binding_candidate=self.binding_candidate,
            runtime=self.runtime,
            tool_ids=self.tool_ids or None,
            origin_session_key=self.origin_session_key,
        )
        return _result(
            (
                f"Created AgentTask {task.task_id} for conversation "
                f"{self.origin_session_key!r}. No robot command has been executed. "
                "Use the task-bound Forge tools to record Queries and Actions."
            ),
            is_error=False,
            task=task.model_dump(mode="json"),
            task_id=task.task_id,
            origin_session_key=task.origin_session_key,
            binding=task.primary_skill_binding.model_dump(mode="json"),
        )

    async def _op_task_get(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        task = self._owned_task(task_id)
        return _result(
            (
                f"AgentTask {task_id} is {task.status.value} "
                f"(tool-execution lifecycle). No semantic user-goal verification is "
                f"performed.\n{_json(_task_payload(task))}"
            ),
            is_error=False,
            task=_task_payload(task),
            task_id=task.task_id,
            semantic_verification="not_performed",
        )

    async def _op_tool_query(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        tool_id = _required_str(arguments, "tool_id")
        parameters = _required_object(arguments, "arguments")
        timeout_ms = _optional_positive_int(arguments, "timeout_ms")
        response = await self.coordinator.invoke_query(
            task_id,
            tool_id,
            parameters,
            timeout_ms=timeout_ms,
            host_caller_id=caller_id,
        )
        data = response.get("data")
        value = data.get("response", data) if isinstance(data, dict) else {}
        outcome = value.get("outcome") if isinstance(value, dict) else None
        result = value.get("result") if isinstance(value, dict) else None
        result_status = result.get("status") if isinstance(result, dict) else None
        succeeded = outcome == "completed" and result_status == "succeeded"
        if succeeded:
            text = (
                f"Forge Query {tool_id} completed for AgentTask {task_id}.\n"
                f"{_json(value)}"
            )
        else:
            text = (
                f"Forge Query {tool_id} did not complete successfully for AgentTask "
                f"{task_id} (outcome={outcome!r}, result.status={result_status!r}). "
                "HTTP success or execution admission is not a successful query.\n"
                f"{_json(value)}"
            )
        return _result(
            text,
            is_error=not succeeded,
            task_id=task_id,
            tool_id=tool_id,
            semantics="query",
            outcome=outcome,
            result_status=result_status,
            data=data,
            execution=_latest_record(
                self.coordinator, task_id, tool_id=tool_id, semantics="query"
            ),
        )

    async def _op_tool_start_action(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        task = self._owned_task(task_id)
        tool_id = _required_str(arguments, "tool_id")
        parameters = _required_object(arguments, "arguments")
        timeout_ms = _optional_positive_int(arguments, "timeout_ms")
        approval = await self._require_approval(
            "start_action",
            task=task,
            tool_id=tool_id,
            arguments=parameters,
            caller_id=caller_id,
        )
        self._assert_approval_unchanged(approval)
        response = await self.coordinator.start_action(
            task_id,
            tool_id,
            parameters,
            timeout_ms=timeout_ms,
            host_caller_id=caller_id,
        )
        invocation_id = data_value(response, "invocation_id")
        attempt_id = data_value(response, "attempt_id")
        record = self.coordinator.require_action_invocation(task_id, invocation_id)
        return await self._observe_started_action(
            task_id=task_id,
            tool_id=tool_id,
            invocation_id=invocation_id,
            attempt_id=attempt_id,
            accepted_response=response,
            record=record,
        )

    async def _observe_started_action(
        self,
        *,
        task_id: str,
        tool_id: str,
        invocation_id: str,
        attempt_id: Any,
        accepted_response: dict[str, Any],
        record: ToolExecutionRecord,
    ) -> ForgeToolResult:
        """Observe an admitted Action for a bounded window and return evidence."""
        timeout_s = self.action_observation_timeout_s
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        deadline = started_at + timeout_s
        latest_response: dict[str, Any] | None = None
        observation_error: dict[str, Any] | None = None
        if timeout_s > 0:
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                try:
                    latest_response = await asyncio.wait_for(
                        self.coordinator.read_action(task_id, invocation_id),
                        timeout=remaining,
                    )
                except asyncio.CancelledError:
                    raise
                except asyncio.TimeoutError:
                    break
                except Exception as exc:  # noqa: BLE001 - admission is already durable
                    observation_error = {
                        "type": type(exc).__name__,
                        "message": str(exc),
                    }
                    break
                record = self.coordinator.require_action_invocation(
                    task_id, invocation_id
                )
                if record.terminal or record.status == "unknown":
                    return _observed_action_result(
                        task_id=task_id,
                        tool_id=tool_id,
                        invocation_id=invocation_id,
                        attempt_id=attempt_id,
                        response=latest_response,
                        record=record,
                    )
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                await asyncio.sleep(
                    min(self.action_observation_poll_interval_s, remaining)
                )
        return _pending_action_result(
            task_id=task_id,
            tool_id=tool_id,
            invocation_id=invocation_id,
            attempt_id=attempt_id,
            response=latest_response or accepted_response,
            record=record,
            waited_seconds=max(0.0, loop.time() - started_at),
            observation_error=observation_error,
        )

    async def _op_tool_action_status(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        invocation_id = _required_str(arguments, "invocation_id")
        response = await self.coordinator.read_action(task_id, invocation_id)
        task = self.coordinator.get_task(task_id)
        record = _owned_record(task, invocation_id, "action")
        return _read_result(
            semantics="action",
            task_id=task_id,
            tool_id=record.tool_id,
            invocation_id=invocation_id,
            response=response,
            record=record,
            label="Action",
        )

    async def _op_tool_action_result(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        invocation_id = _required_str(arguments, "invocation_id")
        response = await self.coordinator.read_action(task_id, invocation_id, result=True)
        task = self.coordinator.get_task(task_id)
        record = _owned_record(task, invocation_id, "action")
        return _read_result(
            semantics="action",
            task_id=task_id,
            tool_id=record.tool_id,
            invocation_id=invocation_id,
            response=response,
            record=record,
            label="Action",
        )

    async def _op_tool_cancel_action(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        invocation_id = _required_str(arguments, "invocation_id")
        response = await self.coordinator.cancel_action(task_id, invocation_id)
        return _result(
            (
                f"Cancellation was requested for Action {invocation_id} in AgentTask "
                f"{task_id}. Acceptance is not proof that motion stopped; poll status "
                "until the Gateway reports a terminal phase."
            ),
            is_error=False,
            task_id=task_id,
            invocation_id=invocation_id,
            semantics="action",
            cancel_status=data_value(response, "cancel_status"),
            remote_state=data_value(response, "phase") or "cancel_requested",
            stopped=False,
            terminal_proven=False,
            response=response,
        )

    async def _op_tool_start_session(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        task = self._owned_task(task_id)
        tool_id = _required_str(arguments, "tool_id")
        parameters = _required_object(arguments, "arguments")
        ownership = _required_str(arguments, "ownership")
        if ownership not in {"task", "shared"}:
            raise ValueError("ownership must be 'task' or 'shared'")
        approval = await self._require_approval(
            "start_session",
            task=task,
            tool_id=tool_id,
            arguments=parameters,
            caller_id=caller_id,
            ownership=ownership,
        )
        self._assert_approval_unchanged(approval)
        response = await self.coordinator.start_session(
            task_id,
            tool_id,
            parameters,
            ownership=ownership,
            host_caller_id=caller_id,
        )
        record = _latest_record(
            self.coordinator,
            task_id,
            tool_id=tool_id,
            semantics="session",
        )
        invocation_id = data_value(response, "invocation_id")
        if ownership == "task":
            ending = (
                "This Session is owned by the task and must be stopped before "
                "task finalization."
            )
        else:
            ending = (
                "This Session is shared; it is not stopped by task finalization and "
                "must be managed by its owner."
            )
        return _result(
            (
                f"Forge Session {tool_id} was accepted for AgentTask {task_id} "
                f"(invocation_id={invocation_id}, ownership={ownership}). {ending}\n"
                f"{_json(response)}"
            ),
            is_error=False,
            task_id=task_id,
            tool_id=tool_id,
            semantics="session",
            ownership=ownership,
            status="accepted",
            terminal=False,
            remote_state="accepted",
            invocation_id=invocation_id,
            attempt_id=data_value(response, "attempt_id"),
            response=response,
            execution=record,
        )

    async def _op_tool_session_status(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        invocation_id = _required_str(arguments, "invocation_id")
        response = await self.coordinator.read_session(task_id, invocation_id)
        task = self.coordinator.get_task(task_id)
        record = _owned_record(task, invocation_id, "session")
        return _read_result(
            semantics="session",
            task_id=task_id,
            tool_id=record.tool_id,
            invocation_id=invocation_id,
            response=response,
            record=record,
            label="Session",
        )

    async def _op_tool_session_result(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        invocation_id = _required_str(arguments, "invocation_id")
        response = await self.coordinator.read_session(task_id, invocation_id, result=True)
        task = self.coordinator.get_task(task_id)
        record = _owned_record(task, invocation_id, "session")
        return _read_result(
            semantics="session",
            task_id=task_id,
            tool_id=record.tool_id,
            invocation_id=invocation_id,
            response=response,
            record=record,
            label="Session",
        )

    async def _op_tool_stop_session(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        invocation_id = _required_str(arguments, "invocation_id")
        response = await self.coordinator.stop_session(task_id, invocation_id)
        return _result(
            (
                f"Stop was requested for Session {invocation_id} in AgentTask {task_id}. "
                "Acceptance is not proof that the Session stopped; poll status until "
                "the Gateway reports a terminal phase."
            ),
            is_error=False,
            task_id=task_id,
            invocation_id=invocation_id,
            semantics="session",
            status="stop_requested",
            stopped=False,
            terminal_proven=False,
            response=response,
        )

    async def _op_task_finalize(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        task = await self.coordinator.finalize_task(task_id)
        if task.outcome == AgentTaskOutcome.TOOL_EXECUTION_SUCCEEDED:
            text = (
                f"Tool execution for AgentTask {task_id} succeeded. This is not "
                "semantic verification of the user goal; no semantic verifier is "
                "configured."
            )
            is_error = False
        elif task.status == AgentTaskStatus.CANCELLED:
            text = (
                f"Tool execution for AgentTask {task_id} was cancelled; cancellation "
                "is not task success or semantic verification."
            )
            is_error = False
        else:
            text = (
                f"Tool execution for AgentTask {task_id} failed. This is not semantic "
                "verification of the user goal."
                f"\n{_json(_task_payload(task))}"
            )
            is_error = True
        return _result(
            text,
            is_error=is_error,
            task=_task_payload(task),
            task_id=task_id,
            status=task.status.value,
            outcome=task.outcome.value if task.outcome is not None else None,
            tool_execution_succeeded=(
                task.outcome == AgentTaskOutcome.TOOL_EXECUTION_SUCCEEDED
            ),
            semantic_verification="not_performed",
        )

    async def _op_task_cancel(
        self, arguments: dict[str, Any], caller_id: str
    ) -> ForgeToolResult:
        task_id = _required_str(arguments, "task_id")
        self._owned_task(task_id)
        reason = _optional_str(arguments, "reason") or "agent_requested"
        task = await self.coordinator.cancel_and_wait(task_id, reason=reason)
        return _result(
            (
                f"Cancellation was requested for AgentTask {task_id}; current status is "
                f"{task.status.value}. Requesting cancellation is not proof that every "
                "task-owned operation stopped. If still cancelling, call forge_task_cancel "
                "again to continue ordered cleanup. No semantic user-goal "
                "verification is performed."
                f"\n{_json(_task_payload(task))}"
            ),
            is_error=task.status == AgentTaskStatus.FAILED,
            task=_task_payload(task),
            task_id=task_id,
            status=task.status.value,
            outcome=task.outcome.value if task.outcome is not None else None,
            semantic_verification="not_performed",
        )


def build_forge_agent_operations(
    *,
    workspace: str | Path,
    client: Any | None = None,
    runtime: Any | None = None,
    tool_ids: Sequence[str] | None = None,
    binding: ForgeSkillBinding | None = None,
    binding_candidate: ForgeSkillBindingCandidate | None = None,
    binding_resolver: ForgeSkillBindingResolver | None = None,
    store: AgentTaskStore | None = None,
    runtime_invocation_ids: MutableSet[str] | None = None,
    runtime_session_ids: MutableSet[str] | None = None,
    runtime_task_binding_ids: MutableSet[str] | None = None,
    control_guard: Callable[[], Awaitable[None]] | None = None,
    start_guard: Callable[[], None] | None = None,
    origin_session_key: str | None = None,
    allow_unowned_tasks: bool = False,
    approval: ApprovalHandler | None = None,
    action_observation_timeout_s: float | None = None,
    action_observation_poll_interval_s: float | None = None,
) -> ForgeAgentOperations:
    """Build the one task-bound Forge toolset for a conversation.

    Supply exactly one binding source: ``binding`` (already frozen),
    ``binding_candidate`` (previewed at Skill activation), or ``tool_ids``
    (freeze at task creation). The live Runtime is required so every task-bound
    call can revalidate its identity and ToolSpecs before reaching the Gateway.
    """
    sources = [
        binding is not None,
        binding_candidate is not None,
        tool_ids is not None,
    ]
    if sum(sources) != 1:
        raise ValueError(
            "pass exactly one of binding, binding_candidate, or tool_ids"
        )
    if runtime is None:
        raise ValueError(
            "Forge task operations require a live Forge Runtime binding"
        )
    runtime_client = getattr(runtime, "client", None)
    if runtime_client is None:
        raise ValueError("the Forge Runtime has no Gateway client")
    if client is not None and client is not runtime_client:
        raise ValueError("client must be the same object as runtime.client")
    active_client = runtime_client
    if binding is not None:
        assert_binding_runtime(binding, runtime)
    if binding_resolver is None and runtime is not None:
        binding_resolver = ForgeSkillBindingResolver(runtime)
    coordinator = AgentTaskCoordinator(
        workspace=workspace,
        client=active_client,
        runtime=runtime,
        binding_resolver=binding_resolver,
        store=store,
        runtime_invocation_ids=runtime_invocation_ids,
        runtime_session_ids=runtime_session_ids,
        runtime_task_binding_ids=runtime_task_binding_ids,
        control_guard=control_guard,
        start_guard=start_guard,
    )
    return ForgeAgentOperations(
        coordinator,
        runtime=runtime,
        tool_ids=tool_ids,
        binding=binding,
        binding_candidate=binding_candidate,
        origin_session_key=origin_session_key,
        allow_unowned_tasks=allow_unowned_tasks,
        approval=approval,
        action_observation_timeout_s=action_observation_timeout_s,
        action_observation_poll_interval_s=action_observation_poll_interval_s,
    )


def _build_tools(
    tool_ids: Sequence[str], *, include_mutations: bool
) -> list[ForgeOperationTool]:
    allowlist = ", ".join(tool_ids) if tool_ids else "the task's frozen allowlist"
    invoke_description = (
        "Arguments are passed to the Gateway without client-side retries. "
        f"Allowed tool IDs: {allowlist}."
    )
    tools = [
        ForgeOperationTool(
            name="forge_tool_context",
            description="Read a Forge ToolSpec and live readiness before invoking it.",
            parameters=_schema({"tool_id": _string_schema()}, ["tool_id"]),
            operation="tool_context",
        ),
        ForgeOperationTool(
            name="forge_task_create",
            description=(
                "Create the single active AgentTask for this conversation after "
                "freezing the live Forge Runtime and ToolSpec identities. This does "
                "not execute the robot."
            ),
            parameters=_schema(
                {
                    "task_description": {
                        "type": "string",
                        "minLength": 1,
                        "description": "What the user asked PAOS to accomplish.",
                    }
                },
                ["task_description"],
            ),
            operation="task_create",
        ),
        ForgeOperationTool(
            name="forge_task_get",
            description=(
                "Read the durable AgentTask, execution records and ownership facts. "
                "The task status is tool-execution lifecycle, not semantic user-goal "
                "verification."
            ),
            parameters=_task_schema(),
            operation="task_get",
        ),
        ForgeOperationTool(
            name="forge_tool_query",
            description=(
                "Invoke a read-only Forge Query bound to this AgentTask. A Query result "
                "is audited on the task. " + invoke_description
            ),
            parameters=_invoke_schema(include_timeout=True),
            operation="tool_query",
        ),
        ForgeOperationTool(
            name="forge_tool_start_action",
            description=(
                "Start a task-bound Forge Action. The Host must approve outside the "
                "model first; model arguments cannot authorize. After admission the "
                "Host performs bounded asynchronous observation and returns terminal "
                "evidence directly when available; if still pending it returns the "
                "accepted/pending status and invocation_id to poll. Admission and "
                "pending are not completion or task success. " + invoke_description
            ),
            parameters=_invoke_schema(include_timeout=True),
            operation="tool_start_action",
        ),
        ForgeOperationTool(
            name="forge_tool_action_status",
            description=(
                "Read and persist this task's Action phase. Only an explicit succeeded "
                "outcome is success; unknown is not retried."
            ),
            parameters=_owned_invocation_schema(),
            operation="tool_action_status",
        ),
        ForgeOperationTool(
            name="forge_tool_action_result",
            description=(
                "Read and persist this task's Action result. Pending and unknown are "
                "not success."
            ),
            parameters=_owned_invocation_schema(),
            operation="tool_action_result",
        ),
        ForgeOperationTool(
            name="forge_tool_cancel_action",
            description=(
                "Request cancellation of this task's Action. Acceptance is not proof "
                "that motion stopped."
            ),
            parameters=_owned_invocation_schema(),
            operation="tool_cancel_action",
        ),
        ForgeOperationTool(
            name="forge_tool_start_session",
            description=(
                "Start a no-deadline Forge Session with explicit ownership. The Host "
                "must approve outside the model first. Task-owned Sessions must be "
                "stopped before finalization. " + invoke_description
            ),
            parameters=_session_start_schema(),
            operation="tool_start_session",
        ),
        ForgeOperationTool(
            name="forge_tool_session_status",
            description="Read and persist this task's Session state.",
            parameters=_owned_invocation_schema(),
            operation="tool_session_status",
        ),
        ForgeOperationTool(
            name="forge_tool_session_result",
            description="Read this task's Session result; pending and unknown are not success.",
            parameters=_owned_invocation_schema(),
            operation="tool_session_result",
        ),
        ForgeOperationTool(
            name="forge_tool_stop_session",
            description=(
                "Request stop for a task-owned Session. Shared/runtime Sessions are "
                "protected from task-triggered stop."
            ),
            parameters=_owned_invocation_schema(),
            operation="tool_stop_session",
        ),
        ForgeOperationTool(
            name="forge_task_finalize",
            description=(
                "Finalize an AgentTask after every task-owned Action/Session is terminal. "
                "The result is tool-execution outcome only, not semantic goal verification."
            ),
            parameters=_task_schema(),
            operation="task_finalize",
        ),
        ForgeOperationTool(
            name="forge_task_cancel",
            description=(
                "Cancel task-owned Actions, then stop task-owned Sessions in reverse "
                "start order. Repeat while cancelling to continue after a terminal observation. "
                "Acceptance is not proof that motion stopped."
            ),
            parameters=_task_schema(reason=True),
            operation="task_cancel",
        ),
    ]
    if not include_mutations:
        tools = [
            tool
            for tool in tools
            if tool.name
            not in {"forge_tool_start_action", "forge_tool_start_session"}
        ]
    return tools


def _read_result(
    *,
    semantics: Literal["action", "session"],
    task_id: str,
    tool_id: str,
    invocation_id: str,
    response: dict[str, Any],
    record: ToolExecutionRecord,
    label: str,
) -> ForgeToolResult:
    status = record.status
    if status == "succeeded":
        text = f"{label} {invocation_id} for {tool_id} succeeded."
    elif status == "failed":
        text = f"{label} {invocation_id} for {tool_id} failed."
    elif status == "unknown":
        text = (
            f"{label} {invocation_id} for {tool_id} has unknown remote state. It may "
            "still be executing; do not resend it. Reconcile or continue polling the "
            "same invocation."
        )
    elif status in {"accepted", "running", "pending"}:
        text = (
            f"{label} {invocation_id} for {tool_id} is {status}; this is not a terminal "
            "state and not success. Poll again."
        )
    elif status == "cancelled":
        text = (
            f"{label} {invocation_id} for {tool_id} was cancelled; cancellation is not "
            "success."
        )
    elif status == "stopped":
        text = f"{label} {invocation_id} for {tool_id} is stopped."
    else:
        text = f"{label} {invocation_id} for {tool_id} is {status}."
    text += f"\n{_json(response)}"
    return _result(
        text,
        is_error=status in {"failed", "unknown"},
        task_id=task_id,
        tool_id=tool_id,
        semantics=semantics,
        invocation_id=invocation_id,
        status=status,
        terminal=record.terminal,
        task_success_implied=False,
        response=response,
        execution=record.model_dump(mode="json"),
    )


def _observed_action_result(
    *,
    task_id: str,
    tool_id: str,
    invocation_id: str,
    attempt_id: Any,
    response: dict[str, Any],
    record: ToolExecutionRecord,
) -> ForgeToolResult:
    status = record.status
    if status == "succeeded":
        text = (
            f"Forge Action {tool_id} for AgentTask {task_id} succeeded "
            f"(invocation_id={invocation_id}). Bounded observation returned terminal "
            "execution evidence directly; this is not semantic task success."
        )
    elif status == "failed":
        text = (
            f"Forge Action {tool_id} for AgentTask {task_id} failed "
            f"(invocation_id={invocation_id}). Bounded observation returned terminal "
            "execution evidence directly; this is not semantic task success."
        )
    elif status == "unknown":
        text = (
            f"Forge Action {tool_id} for AgentTask {task_id} has unknown remote state "
            f"(invocation_id={invocation_id}). It may still be executing; do not resend "
            "it. Reconcile or continue polling the same invocation."
        )
    elif status == "cancelled":
        text = (
            f"Forge Action {tool_id} for AgentTask {task_id} was cancelled "
            f"(invocation_id={invocation_id}); cancellation is not success."
        )
    elif status == "stopped":
        text = (
            f"Forge Action {tool_id} for AgentTask {task_id} is stopped "
            f"(invocation_id={invocation_id})."
        )
    else:
        text = (
            f"Forge Action {tool_id} for AgentTask {task_id} is {status} "
            f"(invocation_id={invocation_id})."
        )
    text += f"\n{_json(response)}"
    return _result(
        text,
        is_error=status in {"failed", "unknown"},
        task_id=task_id,
        tool_id=tool_id,
        semantics="action",
        invocation_id=invocation_id,
        attempt_id=attempt_id,
        status=status,
        terminal=record.terminal,
        remote_state=status,
        task_success_implied=False,
        response=response,
        execution=record.model_dump(mode="json"),
    )


def _pending_action_result(
    *,
    task_id: str,
    tool_id: str,
    invocation_id: str,
    attempt_id: Any,
    response: dict[str, Any],
    record: ToolExecutionRecord,
    waited_seconds: float,
    observation_error: dict[str, Any] | None,
) -> ForgeToolResult:
    status = record.status
    if observation_error is not None:
        observation_note = (
            "Bounded observation could not read the Action's latest status "
            f"({observation_error['type']}: {observation_error['message']}); the "
            "Action may still be executing. "
        )
    else:
        observation_note = (
            f"Bounded observation ended after {waited_seconds:.2f}s while the Action "
            f"was still {status}. "
        )
    text = (
        f"Forge Action {tool_id} was accepted by the Gateway for AgentTask {task_id} "
        f"(invocation_id={invocation_id}). Admission is not completion and not task "
        f"success. {observation_note}Poll forge_tool_action_status or "
        "forge_tool_action_result with the same invocation_id; do not start an "
        "identical action."
    )
    text += f"\n{_json(response)}"
    details: dict[str, Any] = {
        "task_id": task_id,
        "tool_id": tool_id,
        "semantics": "action",
        "status": status,
        "terminal": False,
        "remote_state": status,
        "invocation_id": invocation_id,
        "attempt_id": attempt_id,
        "task_success_implied": False,
        "response": response,
        "execution": record.model_dump(mode="json"),
        "waited_seconds": waited_seconds,
    }
    if observation_error is not None:
        details["observation_error"] = observation_error
    return _result(text, is_error=False, **details)


def _error_result(
    tool: ForgeOperationTool,
    arguments: dict[str, Any],
    error: Exception,
    *,
    task_loader: Callable[[str], AgentTaskRecord] | None = None,
) -> ForgeToolResult:
    details: dict[str, Any] = {"tool": tool.name, "operation": tool.operation}
    task_id = arguments.get("task_id")
    if isinstance(error, ForgeStartSupersededError):
        # A blocked proposal has no execution. Do not attribute a previous
        # invocation or its result to the current call.
        return _result(
            f"{arguments.get('tool_id')} was not started because the user updated the plan. "
            "If revising this proposal, keep all unchanged arguments, including nested fields.",
            is_error=True,
            error="steering_superseded",
            rejected_before_dispatch=True,
            task_id=task_id,
            tool_id=arguments.get("tool_id"),
            **details,
        )
    task: AgentTaskRecord | None = None
    if isinstance(task_id, str) and task_id:
        details["task_id"] = task_id
        if task_loader is not None:
            try:
                task = task_loader(task_id)
                details["task"] = _task_payload(task)
            except Exception:
                task = None
    if task is not None and not isinstance(error, ForgeApprovalDeniedError):
        semantics = {"query"} if tool.operation == "tool_query" else {"action", "session"}
        executions = [item for item in task.execution_records if item.semantics in semantics]
        if executions:
            latest = executions[-1]
            details["execution"] = latest.model_dump(mode="json")
            details["remote_state"] = latest.status
            details["stopped"] = latest.status == "stopped"
            if latest.invocation_id:
                details["invocation_id"] = latest.invocation_id
            if latest.attempt_id:
                details["attempt_id"] = latest.attempt_id
    if isinstance(error, ForgeToolAPIError):
        kind = "timeout" if isinstance(error, ForgeToolAPITimeoutError) else "gateway_error"
        details.update(
            error=kind,
            message=str(error),
            status_code=error.status_code,
            error_code=error.error_code,
            retryable=error.retryable,
        )
        if error.before_dispatch:
            details.update(rejected_before_dispatch=True, remote_state="failed", stopped=False)
            message = f"Forge {tool.operation} failed before dispatch. {error}"
        elif isinstance(error, ForgeToolAPITimeoutError):
            details.update(remote_state="unknown", stopped=False)
            message = (
                f"Forge {tool.operation} timed out. Remote state is unknown; the "
                "operation was not retried and must not be resent blindly. "
                f"{error}"
            )
        elif is_invoke_timeout_rejection(error, arguments.get("timeout_ms")):
            details["rejected_before_dispatch"] = True
            message = (
                f"Gateway rejected {tool.operation} before dispatch. {error}. "
                "Keep the current task and omit timeout_ms to use the Gateway default, "
                "or specify a value within the reported limit."
            )
        else:
            message = f"Forge Gateway rejected {tool.operation}: {error}"
    elif isinstance(error, ForgeSkillBindingError):
        details.update(error="binding_error", message=str(error))
        message = f"Forge binding rejected {tool.operation}: {error}"
    elif isinstance(error, ForgeApprovalRequiredError):
        details.update(error="approval_required", message=str(error))
        message = str(error)
    elif isinstance(error, ForgeApprovalDeniedError):
        details.update(error="approval_denied", message=str(error))
        message = str(error)
    elif isinstance(error, AgentTaskError):
        details.update(error="agent_task", message=str(error))
        message = f"Forge task rejected {tool.operation}: {error}"
    elif isinstance(error, (TypeError, ValueError)):
        details.update(error="invalid_arguments", message=str(error))
        message = f"Invalid arguments for {tool.name}: {error}"
    else:
        details.update(error="host_exception", message=str(error), error_type=type(error).__name__)
        message = f"Forge {tool.operation} failed before a result was available: {error}"
    return ForgeToolResult(
        content=[{"type": "text", "text": message}],
        is_error=True,
        details=details,
    )


def _result(text: str, *, is_error: bool, **details: Any) -> ForgeToolResult:
    return ForgeToolResult(
        content=[{"type": "text", "text": text}],
        is_error=is_error,
        details=details,
    )


def _task_payload(task: AgentTaskRecord) -> dict[str, Any]:
    return task.model_dump(mode="json")


def _latest_record(
    coordinator: AgentTaskCoordinator,
    task_id: str,
    *,
    tool_id: str | None = None,
    semantics: str | None = None,
) -> dict[str, Any] | None:
    try:
        task = coordinator.get_task(task_id)
    except Exception:
        return None
    for record in reversed(task.execution_records):
        if tool_id is not None and record.tool_id != tool_id:
            continue
        if semantics is not None and record.semantics != semantics:
            continue
        return record.model_dump(mode="json")
    return None


def _owned_record(
    task: AgentTaskRecord, invocation_id: str, semantics: str
) -> ToolExecutionRecord:
    for record in task.execution_records:
        if record.invocation_id == invocation_id and record.semantics == semantics:
            return record
    raise AgentTaskError(
        f"{semantics.title()} invocation {invocation_id!r} does not belong to "
        f"AgentTask {task.task_id!r}"
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def data_value(response: dict[str, Any], name: str) -> Any:
    data = response.get("data")
    return data.get(name) if isinstance(data, dict) else None


def _required_str(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _optional_str(arguments: dict[str, Any], name: str) -> str | None:
    value = arguments.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string when supplied")
    return value.strip()


def _required_object(arguments: dict[str, Any], name: str) -> dict[str, Any]:
    value = arguments.get(name)
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a JSON object")
    return value


def _optional_positive_int(arguments: dict[str, Any], name: str) -> int | None:
    value = arguments.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _string_schema() -> dict[str, Any]:
    return {"type": "string", "minLength": 1}


def _task_schema(*, reason: bool = False) -> dict[str, Any]:
    properties: dict[str, Any] = {"task_id": _string_schema()}
    required = ["task_id"]
    if reason:
        properties["reason"] = _string_schema()
    return _schema(properties, required)


def _owned_invocation_schema() -> dict[str, Any]:
    return _schema(
        {
            "task_id": _string_schema(),
            "invocation_id": _string_schema(),
        },
        ["task_id", "invocation_id"],
    )


def _invoke_schema(*, include_timeout: bool) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "task_id": _string_schema(),
        "tool_id": _string_schema(),
        "arguments": {"type": "object"},
    }
    if include_timeout:
        properties["timeout_ms"] = {
            "type": "integer",
            "minimum": 1,
            "description": (
                "Omit to use the Gateway default. This optional invocation deadline in "
                "milliseconds is capped by the Gateway's configured tools.invoke_timeout_ms. "
                "It does not extend the Host observation window."
            ),
        }
    return _schema(properties, ["task_id", "tool_id", "arguments"])


def _session_start_schema() -> dict[str, Any]:
    return _schema(
        {
            "task_id": _string_schema(),
            "tool_id": _string_schema(),
            "arguments": {"type": "object"},
            "ownership": {"type": "string", "enum": ["task", "shared"]},
        },
        ["task_id", "tool_id", "arguments", "ownership"],
    )


__all__ = [
    "ApprovalHandler",
    "DEFAULT_ACTION_OBSERVATION_POLL_INTERVAL_S",
    "DEFAULT_ACTION_OBSERVATION_TIMEOUT_S",
    "ForgeAgentOperations",
    "ForgeApprovalDeniedError",
    "ForgeApprovalRequiredError",
    "ForgeMutationApprovalRequest",
    "ForgeOperationTool",
    "build_forge_agent_operations",
]
