"""Assemble one PAOS conversation over the Node Core and Forge tools."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Coroutine, Sequence

from PhyAgentOS.agent_host.config import DEFAULT_SYSTEM_PROMPT, ModelConfig
from PhyAgentOS.agent_host.context import build_open_message
from PhyAgentOS.agent_host.history import (
    MIGRATION_SOURCE_HOST_CONVERSATION,
    MIGRATION_VERSION,
    Conversation,
    ConversationStore,
    CoreSessionBinding,
    normalize_history_for_model,
)
from PhyAgentOS.agent_host.protocol import (
    ProtocolError,
    tool_result_message,
    user_message,
    validate_compact_message,
    validate_core_message,
    validate_local_tool_authorization,
    validate_open_message,
    validate_refresh_message,
    validate_session_export_message,
    validate_steer_message,
)
from PhyAgentOS.agent_host.skill_tools import SkillToolset
from PhyAgentOS.agent_host.tool_policy import (
    AgentToolset,
    RuntimeBinding,
    RuntimeProvider,
    ToolApproval,
    ToolPolicy,
)
from PhyAgentOS.agent_host.worker import (
    CoreTransport,
    SubprocessCoreTransport,
    WorkerError,
    default_worker_command,
)
from PhyAgentOS.config.loader import load_config
from PhyAgentOS.forge.agent_tools import ForgeQueryTool


class AgentHostError(RuntimeError):
    """The agent Host cannot start or complete an operation."""


class CoreUnavailableError(AgentHostError):
    """The Node Core exited or violated the Host/Core protocol."""


@dataclass
class _SteeringInput:
    notify: Callable[[str, str], None]
    status: str = "received"


@dataclass(frozen=True)
class RunResult:
    """The outcome of one user prompt."""

    run_id: str
    status: str
    text: str
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "completed"


@dataclass(frozen=True)
class SessionExportPage:
    """One bounded, read-only page of Core-owned full model history."""

    conversation_id: str
    core_session_id: str
    messages: list[dict[str, Any]]
    next_cursor: str | None = None

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "core_session_id": self.core_session_id,
            "messages": self.messages,
            "next_cursor": self.next_cursor,
        }

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]


TransportFactory = Callable[[], Awaitable[CoreTransport]]
_IGNORED_RUN_EVENTS = frozenset(
    {"thinking_delta", "retry", "compaction", "queue_update"}
)


async def default_transport_factory() -> CoreTransport:
    return await SubprocessCoreTransport.start(default_worker_command())


class AgentHost:
    """Own the display conversation, tool policy, and Node Core lifecycle.

    The Core session is the sole authority for model context, persistence,
    recovery, compaction, retries, and request history. Once a conversation
    has an explicit Core session binding, the Host only records user-visible
    display messages and audit/lifecycle data and never seeds model history.
    """

    def __init__(
        self,
        conversation: Conversation,
        *,
        store: ConversationStore,
        model: ModelConfig,
        toolset: AgentToolset | None = None,
        tools: Sequence[ForgeQueryTool] = (),
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        transport_factory: TransportFactory | None = None,
        active_runtime: RuntimeBinding | None = None,
        state_store: Any | None = None,
        tool_policy: ToolPolicy | None = None,
        skill_tools: Any | None = None,
        skill_toolset: SkillToolset | None = None,
        runtime_provider: RuntimeProvider | None = None,
        approval: ToolApproval | None = None,
        catalog: Any | None = None,
        task_workspace: str | None = None,
        coding_tools: bool | None = None,
        cleanup_timeout_s: float = 5.0,
        action_observation_timeout_s: float | None = None,
        action_observation_poll_interval_s: float | None = None,
    ) -> None:
        self.conversation = conversation
        self.store = store
        self.model = model
        self.coding_tools = (
            load_config().agent_host.coding_tools if coding_tools is None else coding_tools
        )
        self.cleanup_timeout_s = cleanup_timeout_s
        self.cleanup_warning: str | None = None
        self._paused = False
        self._interrupting = False
        self._cleanup_lock = asyncio.Lock()
        self._cleanup_attempted = False
        self._agent_working_dir = str(task_workspace or Path(store.root).parent)
        self._agent_config_dir = str(Path(self._agent_working_dir) / ".paos-agent")
        # Reserve the single Core event reader before refresh/open can yield.
        # Steering and abort only write to the active run and do not take this lock.
        self._core_lock = asyncio.Lock()
        self._active_run_id: str | None = None
        self._steering_receipts = False
        self._inputs: dict[str, _SteeringInput] = {}
        self._starting_run = False
        self._active_tool_task: asyncio.Task[None] | None = None
        if tool_policy is None:
            if skill_toolset is None and skill_tools is not None:
                skill_toolset = SkillToolset(skill_tools)
            tool_policy = ToolPolicy(
                toolset,
                tools=tools,
                active_runtime=active_runtime,
                state_store=state_store,
                skill_toolset=skill_toolset,
                runtime_provider=runtime_provider,
                approval=approval,
                catalog=catalog,
                conversation_id=conversation.conversation_id,
                task_workspace=task_workspace,
                action_observation_timeout_s=action_observation_timeout_s,
                action_observation_poll_interval_s=action_observation_poll_interval_s,
            )
        self.tool_policy = tool_policy
        self.toolset = tool_policy.toolset
        self.system_prompt = system_prompt
        self._transport_factory = transport_factory or default_transport_factory
        self._transport: CoreTransport | None = None
        self.active_runtime = tool_policy.active_runtime
        self.state_store = tool_policy.state_store
        self._last_refresh_error: str | None = None

    @classmethod
    async def create(
        cls,
        *,
        store: ConversationStore,
        conversation_id: str | None = None,
        model: ModelConfig | None = None,
        client: Any | None = None,
        active_runtime: RuntimeBinding | None = None,
        tool_ids: Sequence[str] | None = None,
        state_store: Any | None = None,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        transport_factory: TransportFactory | None = None,
        skill_tools: Any | None = None,
        skill_toolset: SkillToolset | None = None,
        runtime_provider: RuntimeProvider | None = None,
        approval: ToolApproval | None = None,
        catalog: Any | None = None,
        task_workspace: str | None = None,
        coding_tools: bool | None = None,
        cleanup_timeout_s: float = 5.0,
        action_observation_timeout_s: float | None = None,
        action_observation_poll_interval_s: float | None = None,
    ) -> AgentHost:
        """Load or create a conversation and discover its first read-only Query."""
        if active_runtime is not None and client is not None:
            raise ValueError("pass active_runtime or client, not both")
        conversation = store.load_or_create(conversation_id)
        if active_runtime is not None:
            client = active_runtime.client
        if skill_toolset is None and skill_tools is not None:
            skill_toolset = SkillToolset(skill_tools)
        policy = None
        if client is not None:
            policy = await ToolPolicy.from_client(
                client,
                tool_ids=tool_ids,
                active_runtime=active_runtime,
                state_store=state_store,
                skill_toolset=skill_toolset,
                runtime_provider=runtime_provider,
                approval=approval,
                catalog=catalog,
                conversation_id=conversation.conversation_id,
                task_workspace=task_workspace,
                action_observation_timeout_s=action_observation_timeout_s,
                action_observation_poll_interval_s=action_observation_poll_interval_s,
            )
        host = cls(
            conversation,
            store=store,
            model=model or ModelConfig(),
            system_prompt=system_prompt,
            transport_factory=transport_factory,
            active_runtime=active_runtime,
            state_store=state_store,
            tool_policy=policy,
            skill_tools=skill_tools,
            skill_toolset=skill_toolset,
            runtime_provider=runtime_provider,
            approval=approval,
            catalog=catalog,
            task_workspace=task_workspace,
            coding_tools=coding_tools,
            cleanup_timeout_s=cleanup_timeout_s,
            action_observation_timeout_s=action_observation_timeout_s,
            action_observation_poll_interval_s=action_observation_poll_interval_s,
        )
        await host.start()
        return host

    @property
    def conversation_id(self) -> str:
        return self.conversation.conversation_id

    @property
    def tools(self) -> tuple[ForgeQueryTool, ...]:
        return self.tool_policy.tools

    @property
    def tool_declarations(self) -> list[dict[str, Any]]:
        """All model-facing declarations, including stable Skill-management tools."""
        return self.tool_policy.declarations

    @property
    def core_pid(self) -> int | None:
        transport = self._transport
        return getattr(transport, "pid", None)

    async def start(self) -> None:
        """Start the Core and bind the conversation to a Core-owned session."""
        async with self._core_lock:
            await self._refresh_tools(allow_rebind=False)
            await self._ensure_core()

    async def restart_core(self) -> None:
        """Drop the current Core and reopen the Core-owned session if bound."""
        async with self._core_lock:
            await self._refresh_tools(allow_rebind=False)
            await self._drop_core()
            await self._ensure_core()

    async def submit(
        self,
        text: str,
        *,
        on_text: Callable[[str], None] | None = None,
    ) -> RunResult:
        """Submit one user prompt and return after the Core run settles."""
        return await self._run(
            {
                "type": "prompt",
                "run_id": f"run_{uuid.uuid4().hex}",
                "message": user_message(text, timestamp=time.time()),
            },
            on_text=on_text,
        )

    async def _run(
        self,
        payload: dict[str, Any],
        *,
        on_text: Callable[[str], None] | None = None,
    ) -> RunResult:
        run_id = payload["run_id"]
        if self._core_lock.locked():
            return RunResult(run_id, "failed", "", "another run is active")
        prompt = payload["type"] == "prompt"
        async with self._core_lock:
            try:
                self._starting_run = True
                await self._refresh_tools(allow_rebind=False)
                await self._ensure_core()
                await self._send_refresh()
                if self._interrupting:
                    return RunResult(run_id, "aborted", "")
                if prompt:
                    self._paused = False
                    self._cleanup_attempted = False
                    self.cleanup_warning = None
                    self.conversation.append(payload["message"])
                    self.store.save(self.conversation)
                transport = self._require_transport()
                self._active_run_id = run_id
                self._starting_run = False
                await transport.send(payload)
                result = await self._receive_run(
                    transport,
                    run_id,
                    on_text=on_text,
                    allow_tool_calls=prompt,
                    return_text=prompt,
                )
                if prompt and not result.ok and not self._paused and not self._interrupting:
                    await self.cancel_owned_task(reason="run_" + result.status)
                return result
            except (AgentHostError, WorkerError, ProtocolError) as error:
                await self._drop_core()
                return RunResult(run_id, "failed", "", str(error))
            except asyncio.CancelledError:
                # An abandoned reader must not leave events for the next run.
                await self._drop_core()
                if prompt and not self._paused and not self._interrupting:
                    await self.cancel_owned_task(reason="run_interrupted")
                raise
            finally:
                try:
                    for input_id in self._inputs:
                        self._update_input(input_id, "unconfirmed")
                finally:
                    # The terminal can disconnect while receiving a final receipt.
                    self._inputs.clear()
                    self.tool_policy.steering_blocked = False
                    self._active_run_id = None
                    self._starting_run = False
                    self._interrupting = False

    async def _receive_run(
        self,
        transport: CoreTransport,
        run_id: str,
        *,
        on_text: Callable[[str], None] | None = None,
        allow_tool_calls: bool = True,
        return_text: bool = True,
    ) -> RunResult:
        """Consume Core events for one run until it settles or the Core fails."""
        text_parts: list[str] = []
        last_assistant_text = ""
        try:
            while True:
                incoming = await transport.receive()
                if incoming is None:
                    await self._drop_core()
                    return RunResult(
                        run_id,
                        "failed",
                        last_assistant_text if return_text else "",
                        "agent Core exited before the run settled; history is preserved "
                        "and the next prompt will restart it",
                    )
                incoming = validate_core_message(incoming)
                message_type = incoming["type"]
                event_run_id = incoming.get("run_id")
                if message_type == "input_status":
                    if event_run_id == run_id:
                        self._update_input(incoming["input_id"], incoming["status"], incoming.get("message"))
                    continue
                if event_run_id is not None and event_run_id != run_id:
                    raise ProtocolError(
                        f"Core message {message_type!r} belongs to run "
                        f"{event_run_id!r}, not the active run {run_id!r}"
                    )

                if message_type == "text_delta":
                    delta = incoming["delta"]
                    text_parts.append(delta)
                    if on_text is not None:
                        on_text(delta)
                    continue

                if message_type in _IGNORED_RUN_EVENTS:
                    continue

                if message_type == "assistant_display":
                    self._record_assistant_display(incoming)
                    if incoming["stopReason"] not in {"error", "aborted"}:
                        self.tool_policy.observe_assistant_message()
                        last_assistant_text = incoming["text"]
                    continue

                if self._interrupting and message_type in {"tool_call", "local_tool_call"}:
                    continue
                if message_type == "tool_call":
                    if not allow_tool_calls:
                        raise ProtocolError(
                            f"unexpected Core message during compaction: {message_type!r}"
                        )
                    await self._run_inflight_tool(
                        self._execute_tool_call(incoming)
                    )
                    continue

                if message_type == "local_tool_call":
                    if not allow_tool_calls:
                        raise ProtocolError("unexpected local tool call during compaction")
                    await self._run_inflight_tool(
                        self._handle_local_tool_call(transport, incoming)
                    )
                    continue

                if message_type == "local_tool_result":
                    self._record_local_tool_event(incoming)
                    continue

                if message_type == "run_settled":
                    self._settle_event_status(incoming)
                    self._append_audit(
                        "run_settled",
                        run_id=run_id,
                        status=incoming["status"],
                        error=incoming.get("error"),
                    )
                    final_text = (
                        last_assistant_text or "".join(text_parts)
                        if return_text
                        else ""
                    )
                    return RunResult(
                        run_id,
                        incoming["status"],
                        final_text,
                        incoming.get("error"),
                    )

                if message_type == "error":
                    self._append_audit(
                        "core_error",
                        message=str(incoming.get("message", "agent Core protocol error")),
                    )
                    await self._drop_core()
                    return RunResult(
                        run_id,
                        "failed",
                        (last_assistant_text or "".join(text_parts))
                        if return_text
                        else "",
                        str(incoming.get("message", "agent Core protocol error")),
                    )

                raise ProtocolError(f"unexpected Core message during a run: {message_type!r}")
        except (AgentHostError, WorkerError, ProtocolError) as error:
            await self._drop_core()
            return RunResult(
                run_id,
                "failed",
                last_assistant_text if return_text else "",
                str(error),
            )

    async def steer(
        self, text: str, *, on_status: Callable[[str, str], None] | None = None,
    ) -> bool:
        """Return whether the correction was sent. Optional receipts track delivery."""
        if on_status is None:
            return await self._send_active_input("steer", text)

        input_id = uuid.uuid4().hex
        if self._active_run_id is None and not self._starting_run:
            on_status(input_id, "unconfirmed")
            return False

        self._inputs[input_id] = _SteeringInput(on_status)
        return await self._send_active_input("steer", text, input_id)

    async def follow_up(self, text: str) -> bool:
        """Queue a follow-up message on the active run."""
        return await self._send_active_input("follow_up", text)

    async def _send_active_input(
        self, message_type: str, text: str, input_id: str | None = None,
    ) -> bool:
        if self._active_run_id is None or self._transport is None:
            if input_id is not None:
                self._update_input(input_id, "unconfirmed")
            return False
        if input_id is not None:
            self._update_input(input_id, "received")
            if not self._steering_receipts:
                self._update_input(input_id, "unsupported")
                return False
        payload = {
            "type": message_type,
            "run_id": self._active_run_id,
            "message": user_message(text, timestamp=time.time()),
        }
        if input_id is not None:
            payload["input_id"] = input_id
        validate_steer_message(payload)
        try:
            await self._transport.send(payload)
            return True
        except (WorkerError, ProtocolError):
            if input_id is None:
                await self._drop_core()
            else:
                self._update_input(input_id, "unconfirmed")
            return False

    def _update_input(self, input_id: str, status: str, message: dict[str, Any] | None = None) -> None:
        item = self._inputs.get(input_id)
        # Only an applied input can subsequently disappear from a request.
        expected = "applied" if status == "invalidated" else "received"
        if item is None or item.status != expected:
            return
        if status == "applied" and message is not None:
            self.conversation.append(message)
            self.store.save(self.conversation)
        item.status = status
        # Keep earlier proposals blocked until every update has been applied.
        self.tool_policy.steering_blocked = any(i.status != "applied" for i in self._inputs.values())
        self._append_audit("input_status", run_id=self._active_run_id, input_id=input_id, status=status)
        item.notify(input_id, status)

    async def pause(self) -> bool:
        """Interrupt only the model. Keep this conversation's Forge task resumable."""
        self._paused = True
        interrupted = await self._interrupt_run()
        await self._wait_for_interrupted_tool()
        return interrupted

    async def abort(self) -> bool:
        """Interrupt the model and request ordered cleanup of this conversation's task."""
        self._paused = False
        interrupted = await self._interrupt_run()
        await self.cancel_owned_task(reason="agent_aborted")
        return interrupted

    async def cancel_owned_task(self, *, reason: str = "user_requested") -> str | None:
        """Return a recovery hint when termination could not be verified."""
        async with self._cleanup_lock:
            await self._wait_for_interrupted_tool()
            try:
                self.cleanup_warning = await self.tool_policy.cancel_owned_task(
                    reason=reason, timeout_s=self.cleanup_timeout_s
                )
            except Exception as exc:
                self.cleanup_warning = f"Task cleanup could not be verified: {exc}"
            self._cleanup_attempted = True
            self._append_audit("task_cleanup", reason=reason, warning=self.cleanup_warning)
            return self.cleanup_warning

    async def _interrupt_run(self) -> bool:
        if self._active_run_id is None or self._transport is None:
            # A prompt can still be opening the worker or refreshing tools.
            if self._starting_run:
                self._interrupting = True
            return False
        self._interrupting = True
        self._cancel_active_tool()
        try:
            await self._transport.send(
                {"type": "abort", "run_id": self._active_run_id}
            )
            return True
        except (WorkerError, ProtocolError):
            await self._drop_core()
            return False

    async def compact(self, custom_instructions: str | None = None) -> RunResult:
        """Run one manual compaction of the conversation context."""
        payload: dict[str, Any] = {"type": "compact", "run_id": f"compact_{uuid.uuid4().hex}"}
        if custom_instructions:
            payload["custom_instructions"] = custom_instructions
        validate_compact_message(payload)
        return await self._run(payload)

    async def export_core_session(
        self,
        *,
        cursor: str | None = None,
        max_entries: int | None = None,
        max_bytes: int | None = None,
    ) -> SessionExportPage:
        """Read one bounded page of full Core-owned model history.

        This is a read-only control request through the Node Core protocol. It
        never reads Core session files directly, never writes Host display
        history, and never refreshes or mutates the model context. Use
        ``next_cursor`` to continue until it is ``None``.
        """
        if self._core_lock.locked():
            raise AgentHostError("another run is active")
        async with self._core_lock:
            return await self._export_page(cursor, max_entries, max_bytes)

    async def _export_page(
        self, cursor: str | None, max_entries: int | None, max_bytes: int | None
    ) -> SessionExportPage:
        await self._ensure_core()
        binding = self.conversation.core_binding
        if binding is None:
            raise AgentHostError("conversation has no Core session binding")
        request_id = f"export_{uuid.uuid4().hex}"
        payload: dict[str, Any] = {
            "type": "session_export",
            "request_id": request_id,
            "conversation_id": self.conversation_id,
            "core_session_id": binding.core_session_id,
        }
        if cursor is not None:
            payload["cursor"] = cursor
        if max_entries is not None:
            payload["max_entries"] = max_entries
        if max_bytes is not None:
            payload["max_bytes"] = max_bytes
        validate_session_export_message(payload)
        transport = self._require_transport()
        try:
            await transport.send(payload)
        except (WorkerError, ProtocolError) as error:
            await self._drop_core()
            raise CoreUnavailableError(str(error)) from error
        while True:
            try:
                incoming = await transport.receive()
            except WorkerError as error:
                await self._drop_core()
                raise CoreUnavailableError(str(error)) from error
            if incoming is None:
                await self._drop_core()
                raise CoreUnavailableError(
                    "agent Core exited before session export completed"
                )
            try:
                incoming = validate_core_message(incoming)
            except ProtocolError as error:
                await self._drop_core()
                raise CoreUnavailableError(
                    f"agent Core sent an invalid session export response: {error}"
                ) from error
            if incoming["type"] == "error":
                message = str(
                    incoming.get("message", "agent Core rejected session export")
                )
                await self._drop_core()
                raise CoreUnavailableError(message)
            if incoming["type"] != "session_export_result":
                await self._drop_core()
                raise CoreUnavailableError(
                    "unexpected Core message during session export: "
                    f"{incoming['type']!r}"
                )
            if incoming["request_id"] != request_id:
                await self._drop_core()
                raise CoreUnavailableError(
                    "agent Core session export response has a different request_id"
                )
            if (
                incoming["conversation_id"] != self.conversation_id
                or incoming["core_session_id"] != binding.core_session_id
            ):
                await self._drop_core()
                raise CoreUnavailableError(
                    "agent Core session export identity mismatch: "
                    f"conversation {self.conversation_id!r} / session "
                    f"{binding.core_session_id!r} vs "
                    f"{incoming['conversation_id']!r} / "
                    f"{incoming['core_session_id']!r}"
                )
            return SessionExportPage(
                conversation_id=incoming["conversation_id"],
                core_session_id=incoming["core_session_id"],
                messages=incoming["messages"],
                next_cursor=incoming.get("next_cursor"),
            )

    async def export_session_history(
        self,
        *,
        cursor: str | None = None,
        max_entries: int | None = None,
        max_bytes: int | None = None,
    ) -> SessionExportPage:
        """Alias for ``export_core_session``."""
        return await self.export_core_session(
            cursor=cursor,
            max_entries=max_entries,
            max_bytes=max_bytes,
        )

    async def session_export(
        self,
        *,
        cursor: str | None = None,
        max_entries: int | None = None,
        max_bytes: int | None = None,
    ) -> SessionExportPage:
        """Alias for ``export_core_session``."""
        return await self.export_core_session(
            cursor=cursor,
            max_entries=max_entries,
            max_bytes=max_bytes,
        )

    async def close(self) -> None:
        """Close the Core and clean up owned work unless explicitly paused."""
        self._interrupting = True
        self._cancel_active_tool()
        if not self._paused and not self._cleanup_attempted:
            await self.cancel_owned_task(reason="agent_closed")
        transport = self._transport
        self._transport = None
        if transport is not None:
            try:
                await transport.send({"type": "close"})
            except (WorkerError, ProtocolError):
                pass
            await transport.close()
        await self.tool_policy.close()

    async def _ensure_core(self) -> None:
        if self._transport is not None:
            return
        migration = self._pending_migration()
        transport = await self._transport_factory()
        try:
            ready = await transport.receive()
            if ready is None:
                raise CoreUnavailableError("agent Core exited before sending ready")
            try:
                ready = validate_core_message(ready)
            except ProtocolError as error:
                raise CoreUnavailableError(
                    f"incompatible agent Core protocol: {error}"
                ) from error
            if ready["type"] != "ready":
                raise CoreUnavailableError(
                    f"agent Core sent {ready['type']!r} instead of ready"
                )
            self._steering_receipts = ready.get("steering_receipts", False)
            open_message = self._open_message(migration=migration)
            validate_open_message(open_message)
            await transport.send(open_message)
            while True:
                response = await transport.receive()
                if response is None:
                    raise CoreUnavailableError("agent Core exited during open")
                try:
                    response = validate_core_message(response)
                except ProtocolError as error:
                    raise CoreUnavailableError(
                        f"agent Core sent an invalid message during open: {error}"
                    ) from error
                if response["type"] == "opened":
                    self._bind_core_session(response, migration=migration)
                    break
                if response["type"] == "error":
                    raise CoreUnavailableError(
                        str(response.get("message", "agent Core rejected open"))
                    )
                raise CoreUnavailableError(
                    f"unexpected Core message during open: {response['type']!r}"
                )
        except BaseException:
            await transport.close()
            raise
        self._transport = transport

    def _pending_migration(self) -> dict[str, Any] | None:
        if self.conversation.core_binding is not None:
            return None
        if not self.conversation.messages:
            return None
        return {
            "source": MIGRATION_SOURCE_HOST_CONVERSATION,
            "version": MIGRATION_VERSION,
            "history": normalize_history_for_model(self.conversation.messages),
        }

    def _bind_core_session(
        self,
        opened: dict[str, Any],
        *,
        migration: dict[str, Any] | None,
    ) -> None:
        if opened["conversation_id"] != self.conversation_id:
            raise CoreUnavailableError("agent Core opened a different conversation")
        core_session_id = opened["core_session_id"]
        source = opened["session_source"]
        existing = self.conversation.core_binding
        if existing is not None:
            if source != "existing" or core_session_id != existing.core_session_id:
                raise CoreUnavailableError(
                    "agent Core session identity mismatch: Host binding "
                    f"{existing.core_session_id!r} vs Core "
                    f"{core_session_id!r} ({source})"
                )
            return
        if migration is not None:
            if source == "migrated":
                marker = opened.get("migration")
                if (
                    not isinstance(marker, dict)
                    or marker.get("source") != migration["source"]
                    or marker.get("version") != migration["version"]
                ):
                    raise CoreUnavailableError(
                        "agent Core did not confirm the Host migration marker"
                    )
                binding = CoreSessionBinding(
                    core_session_id=core_session_id,
                    migration={
                        "source": migration["source"],
                        "version": migration["version"],
                        "lossless": False,
                        "migrated_at": time.time(),
                    },
                )
            elif source == "existing":
                # Core already had a usable session and is authoritative; keep
                # the Host display record without overwriting Core history.
                binding = CoreSessionBinding(core_session_id=core_session_id)
            else:
                raise CoreUnavailableError(
                    "agent Core did not migrate legacy Host history; refusing to "
                    f"start with source {source!r}"
                )
        else:
            if source == "migrated":
                raise CoreUnavailableError(
                    "agent Core reported an unexpected migration without a Host migration payload"
                )
            if source not in {"existing", "created"}:
                raise CoreUnavailableError(
                    f"agent Core opened an unsupported session source: {source!r}"
                )
            binding = CoreSessionBinding(core_session_id=core_session_id)
        self.conversation.core_binding = binding
        self.conversation.updated_at = time.time()
        self.store.save(self.conversation)
        self._append_audit(
            "core_session",
            core_session_id=binding.core_session_id,
            session_source=source,
            migration=binding.migration,
        )

    def _open_message(
        self,
        *,
        migration: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        binding = self.conversation.core_binding
        return build_open_message(
            conversation_id=self.conversation_id,
            system_prompt=self.system_prompt,
            system_context=self._context_text(),
            tools=self.tool_policy.declarations,
            model=self.model,
            core_session_id=binding.core_session_id if binding else None,
            migration=migration if binding is None else None,
            cwd=self._agent_working_dir,
            agent_dir=self._agent_config_dir,
            coding_tools=self.coding_tools,
        )

    def _cancel_active_tool(self) -> None:
        task = self._active_tool_task
        if task is not None and not task.done() and not task.cancelling():
            task.cancel()

    async def _wait_for_interrupted_tool(self) -> None:
        # A late admission receipt must reach the journal even on pause.
        tool = self._active_tool_task
        if tool is not None and not tool.done() and tool.cancelling():
            await asyncio.gather(tool, return_exceptions=True)

    async def _run_inflight_tool(self, operation: Coroutine[Any, Any, None]) -> None:
        """Run one Host tool operation as a cancellable task during receive.

        Awaiting the operation directly inside _receive_run would keep the
        receive loop from observing the Core's settlement after abort().
        """
        task = asyncio.create_task(operation)
        self._active_tool_task = task
        try:
            await task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if task.cancelled() and (current is None or current.cancelling() == 0):
                # abort()/close() interrupted this operation; the Core settles
                # the aborted run without needing the stale tool_result.
                return
            raise
        finally:
            if self._active_tool_task is task:
                self._active_tool_task = None

    async def _execute_tool_call(self, message: dict[str, Any]) -> None:
        tool_call_id = message["tool_call_id"]
        name = message["name"]
        arguments = message.get("arguments", {})
        caller_id = (
            f"paos:agent:{self.conversation_id}:{message['run_id']}:{tool_call_id}"
        )
        self._append_audit(
            "tool_call",
            run_id=message["run_id"],
            tool_call_id=tool_call_id,
            tool_name=name,
            arguments=arguments,
        )
        result = await self.tool_policy.execute(
            name,
            arguments,
            caller_id=caller_id,
        )
        runtime_changed = bool(
            isinstance(result.details, dict)
            and result.details.get("runtime_changed")
        )
        self._append_audit(
            "tool_result",
            run_id=message["run_id"],
            tool_call_id=tool_call_id,
            tool_name=name,
            is_error=result.is_error,
            content=result.content,
            details=result.details,
        )

        canonical = tool_result_message(
            tool_call_id=tool_call_id,
            tool_name=name,
            content=result.content,
            is_error=result.is_error,
            details=result.details,
            timestamp=time.time(),
        )
        self.conversation.append(canonical)
        self.store.save(self.conversation)

        # Lifecycle operations change the executable tool set. Refresh and
        # announce the new declarations before the model can issue another call.
        await self._refresh_tools(allow_rebind=runtime_changed)
        await self._send_refresh()

        transport = self._require_transport()
        wire: dict[str, Any] = {
            "type": "tool_result",
            "run_id": message["run_id"],
            "tool_call_id": tool_call_id,
            "tool_name": name,
            "content": result.content,
            "is_error": result.is_error,
        }
        if result.details is not None:
            wire["details"] = result.details
        await transport.send(wire)

    async def _handle_local_tool_call(
        self, transport: CoreTransport, message: dict[str, Any]
    ) -> None:
        arguments = message["arguments"]
        decision = (
            await self.tool_policy.approve_local_tool(message["name"], arguments)
            if message["mutating"]
            else None
        )
        approved = decision is None or decision.approved
        self._append_local_tool_audit(
            message["tool_call_id"],
            message["name"],
            arguments,
            phase="authorized" if approved else "denied",
            approved=approved,
            approved_by=decision.approved_by if decision else "host_policy",
            reason=decision.reason if decision else None,
        )
        response = {
            "type": "local_tool_authorization",
            "run_id": message["run_id"],
            "tool_call_id": message["tool_call_id"],
            "approved": approved,
            "approved_by": decision.approved_by if decision else "host_policy",
            **({"reason": decision.reason} if decision and decision.reason else {}),
        }
        validate_local_tool_authorization(response)
        await transport.send(response)

    def _record_local_tool_event(self, message: dict[str, Any]) -> None:
        self._append_local_tool_audit(
            message["tool_call_id"],
            message["name"],
            message["arguments"],
            phase="completed",
            is_error=message["is_error"],
            result=message["content"],
            approved_by=message.get("approved_by"),
        )

    def _record_assistant_display(self, message: dict[str, Any]) -> None:
        """Persist a lightweight assistant projection and its usage/error audit."""
        text = message["text"]
        stop_reason = message["stopReason"]
        tool_calls = message.get("toolCalls", [])
        self._append_audit(
            "assistant_lifecycle",
            run_id=message["run_id"],
            stop_reason=stop_reason,
            text_length=len(text),
            tool_call_count=len(tool_calls),
            usage=message.get("usage"),
            error=message.get("errorMessage"),
        )
        if stop_reason in {"error", "aborted"}:
            return
        content: list[dict[str, Any]] = []
        if text:
            content.append({"type": "text", "text": text})
        for call in tool_calls:
            content.append(
                {
                    "type": "toolCall",
                    "id": call["id"],
                    "name": call["name"],
                    "arguments": call["arguments"],
                }
            )
        if not content:
            return
        display = {
            "role": "assistant",
            "content": content,
            "stopReason": stop_reason,
            "timestamp": message["timestamp"],
        }
        if message.get("usage") is not None:
            display["usage"] = message["usage"]
        if message.get("errorMessage") is not None:
            display["errorMessage"] = message["errorMessage"]
        self.conversation.append(display)
        self.store.save(self.conversation)

    def _append_audit(self, event: str, **fields: Any) -> None:
        audit_path = self.store.root / f"{self.conversation_id}.audit.jsonl"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": time.time(),
            "conversation_id": self.conversation_id,
            "event": event,
            **fields,
        }
        with audit_path.open("a", encoding="utf-8") as audit:
            audit.write(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str))
            audit.write("\n")

    def _append_local_tool_audit(
        self,
        tool_call_id: str,
        name: str,
        arguments: dict[str, Any],
        *,
        phase: str,
        **details: Any,
    ) -> None:
        audit_path = self.store.root / f"{self.conversation_id}.coding-tools.jsonl"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": time.time(),
            "conversation_id": self.conversation_id,
            "tool_call_id": tool_call_id,
            "tool_name": name,
            "phase": phase,
            "arguments": arguments,
            **details,
        }
        with audit_path.open("a", encoding="utf-8") as audit:
            audit.write(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str))
            audit.write("\n")

    async def _refresh_tools(self, *, allow_rebind: bool) -> None:
        try:
            await self.tool_policy.refresh(allow_rebind=allow_rebind)
            self._last_refresh_error = None
        except Exception as error:
            # The last known declarations stay usable; the context reports why
            # they could not be refreshed.
            self._last_refresh_error = f"{type(error).__name__}: {error}"

    async def _send_refresh(self) -> None:
        transport = self._require_transport()
        refresh = {
            "type": "refresh",
            "tools": self.tool_policy.declarations,
            "system_context": self._context_text(),
        }
        validate_refresh_message(refresh)
        await transport.send(refresh)

    def _context_text(self) -> str:
        context = self.tool_policy.context_text()
        if self.coding_tools:
            context += (
                "\nUse read({path: result_file}) for benchmark JSON. Relative paths use "
                f"the Agent workspace {self._agent_working_dir}. Prefer an absolute result_file. "
                "Older Skills may call read_file, write_file, edit_file, list_dir or exec. "
                "Their current equivalents are read, write, edit, ls and bash."
            )
        else:
            context += "\nLocal coding tools are disabled. Do not invent benchmark file contents."
        if self._last_refresh_error:
            context += (
                "\nHost declaration refresh error: " + self._last_refresh_error
            )
        return context

    def _require_transport(self) -> CoreTransport:
        if self._transport is None:
            raise CoreUnavailableError("agent Core is not running")
        return self._transport

    async def _drop_core(self) -> None:
        transport = self._transport
        self._transport = None
        if transport is not None:
            await transport.close()

    def _settle_event_status(self, message: dict[str, Any]) -> None:
        if message["status"] not in {"completed", "failed", "aborted"}:
            raise ProtocolError(f"invalid run status: {message['status']!r}")


__all__ = [
    "AgentHost",
    "AgentHostError",
    "AgentToolset",
    "CoreUnavailableError",
    "RunResult",
    "SessionExportPage",
    "RuntimeBinding",
    "RuntimeProvider",
    "ToolApproval",
    "ToolPolicy",
]
