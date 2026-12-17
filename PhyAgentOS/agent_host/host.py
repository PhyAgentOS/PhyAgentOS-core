"""Assemble one PAOS conversation over the Node Core and Forge tools."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Sequence

from PhyAgentOS.agent_host.config import DEFAULT_SYSTEM_PROMPT, ModelConfig
from PhyAgentOS.agent_host.context import (
    build_open_message,
    normalize_history_for_model,
)
from PhyAgentOS.agent_host.history import Conversation, ConversationStore
from PhyAgentOS.agent_host.protocol import (
    ProtocolError,
    tool_result_message,
    user_message,
    validate_core_message,
    validate_refresh_message,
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
from PhyAgentOS.forge.agent_tools import ForgeQueryTool


class AgentHostError(RuntimeError):
    """The agent Host cannot start or complete an operation."""


class CoreUnavailableError(AgentHostError):
    """The Node Core exited or violated the Host/Core protocol."""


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


TransportFactory = Callable[[], Awaitable[CoreTransport]]


async def default_transport_factory() -> CoreTransport:
    return await SubprocessCoreTransport.start(default_worker_command())


class AgentHost:
    """Own conversation history, model/tool policy, and the Node Core lifecycle."""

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
    ) -> None:
        self.conversation = conversation
        self.store = store
        self.model = model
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
        """Start the Core if needed and replay Host history into it."""
        await self._refresh_tools(allow_rebind=False)
        await self._ensure_core()

    async def restart_core(self) -> None:
        """Drop the current Core and rebuild it from Host-owned history."""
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
        message = user_message(text, timestamp=time.time())
        run_id = f"run_{uuid.uuid4().hex}"
        try:
            await self._refresh_tools(allow_rebind=False)
            await self._ensure_core()
            await self._send_refresh()
            self.conversation.append(message)
            self.store.save(self.conversation)
            transport = self._require_transport()
            await transport.send(
                {
                    "type": "prompt",
                    "run_id": run_id,
                    "message": message,
                }
            )
        except (AgentHostError, WorkerError, ProtocolError) as error:
            await self._drop_core()
            return RunResult(run_id, "failed", "", str(error))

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
                        last_assistant_text,
                        "agent Core exited before the run settled; history is preserved "
                        "and the next prompt will restart it",
                    )
                incoming = validate_core_message(incoming)
                message_type = incoming["type"]
                event_run_id = incoming.get("run_id")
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

                if message_type == "message":
                    assistant = incoming["message"]
                    if assistant.get("stopReason") not in {"error", "aborted"}:
                        self.tool_policy.observe_assistant_message()
                        self.conversation.append(assistant)
                        self.store.save(self.conversation)
                        last_assistant_text = _assistant_text(assistant)
                    continue

                if message_type == "history_compacted":
                    self.conversation.messages = incoming["messages"]
                    self.store.save(self.conversation)
                    continue

                if message_type == "tool_call":
                    await self._execute_tool_call(incoming)
                    continue

                if message_type == "run_settled":
                    self._settle_event_status(incoming)
                    final_text = last_assistant_text or "".join(text_parts)
                    return RunResult(
                        run_id,
                        incoming["status"],
                        final_text,
                        incoming.get("error"),
                    )

                if message_type == "error":
                    await self._drop_core()
                    return RunResult(
                        run_id,
                        "failed",
                        last_assistant_text or "".join(text_parts),
                        str(incoming.get("message", "agent Core protocol error")),
                    )

                raise ProtocolError(f"unexpected Core message during a run: {message_type!r}")
        except (AgentHostError, WorkerError, ProtocolError) as error:
            await self._drop_core()
            return RunResult(run_id, "failed", last_assistant_text, str(error))
        finally:
            self._normalize_history_and_save()

    async def close(self) -> None:
        """Close the Core and the Host-side Forge client."""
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
        self._normalize_history_and_save()
        transport = await self._transport_factory()
        try:
            ready = await transport.receive()
            if ready is None:
                raise CoreUnavailableError("agent Core exited before sending ready")
            ready = validate_core_message(ready)
            if ready["type"] != "ready":
                raise CoreUnavailableError(
                    f"agent Core sent {ready['type']!r} instead of ready"
                )
            await transport.send(self._open_message())
            while True:
                response = await transport.receive()
                if response is None:
                    raise CoreUnavailableError("agent Core exited during open")
                response = validate_core_message(response)
                if response["type"] == "opened":
                    if response["conversation_id"] != self.conversation_id:
                        raise CoreUnavailableError(
                            "agent Core opened a different conversation"
                        )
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

    def _open_message(self) -> dict[str, Any]:
        return build_open_message(
            conversation_id=self.conversation_id,
            system_prompt=self.system_prompt,
            system_context=self._context_text(),
            messages=self.conversation.messages,
            tools=self.tool_policy.declarations,
            model=self.model,
        )

    async def _execute_tool_call(self, message: dict[str, Any]) -> None:
        tool_call_id = message["tool_call_id"]
        name = message["name"]
        arguments = message.get("arguments", {})
        caller_id = (
            f"paos:agent:{self.conversation_id}:{message['run_id']}:{tool_call_id}"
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
        if self._last_refresh_error:
            context += (
                "\nHost declaration refresh error: " + self._last_refresh_error
            )
        return context

    def _normalize_history_and_save(self) -> None:
        normalized = normalize_history_for_model(self.conversation.messages)
        if normalized != self.conversation.messages:
            self.conversation.messages = normalized
            self.store.save(self.conversation)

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


def _assistant_text(message: dict[str, Any]) -> str:
    return "".join(
        block.get("text", "")
        for block in message.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    )


__all__ = [
    "AgentHost",
    "AgentHostError",
    "AgentToolset",
    "CoreUnavailableError",
    "RunResult",
    "RuntimeBinding",
    "RuntimeProvider",
    "ToolApproval",
    "ToolPolicy",
]
