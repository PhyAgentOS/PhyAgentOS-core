from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host import (
    PROTOCOL_VERSION,
    AgentHost,
    ConversationStore,
    ModelConfig,
)
from PhyAgentOS.agent_host.protocol import tool_result_message, user_message
from PhyAgentOS.agent_host.tool_policy import ApprovalDecision
from PhyAgentOS.agent_host.worker import CoreTransport
from PhyAgentOS.forge.agent_tools import ForgeQueryTool, ForgeToolResult

SendHandler = Callable[["FakeTransport", dict[str, Any]], Awaitable[None]]


class FakeTransport:
    def __init__(self, on_send: SendHandler) -> None:
        self.on_send = on_send
        self.sent: list[dict[str, Any]] = []
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.closed = False

    async def send(self, message: dict[str, Any]) -> None:
        self.sent.append(message)
        await self.on_send(self, message)

    async def receive(self) -> dict[str, Any] | None:
        return await self.queue.get()

    async def close(self) -> None:
        self.closed = True
        await self.queue.put(None)

    async def emit(self, message: dict[str, Any]) -> None:
        await self.queue.put(message)


class FakeToolset:
    def __init__(self) -> None:
        self.tools = [
            ForgeQueryTool(
                name="forge_query_sim_get_robot_info",
                tool_id="sim.get_robot_info",
                description="Read the current robot",
                parameters={"type": "object", "properties": {}},
            )
        ]
        self.calls: list[tuple[str, dict[str, Any], str]] = []
        self.closed = False
        self.error: Exception | None = None

    def get(self, model_name: str) -> ForgeQueryTool | None:
        return next((tool for tool in self.tools if tool.name == model_name), None)

    async def invoke(
        self,
        tool: ForgeQueryTool,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        self.calls.append((tool.tool_id, arguments, caller_id))
        if self.error is not None:
            raise self.error
        return ForgeToolResult(
            content=[{"type": "text", "text": '{"robot": "piper", "joints": 6}'}],
            is_error=False,
            details={"tool_id": tool.tool_id, "semantics": "query"},
        )

    async def close(self) -> None:
        self.closed = True


def assistant(text: str, *, stop_reason: str = "stop") -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "stopReason": stop_reason,
        "timestamp": 10,
    }


def assistant_tool_call(tool_call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [
            {"type": "toolCall", "id": tool_call_id, "name": name, "arguments": arguments}
        ],
        "stopReason": "toolUse",
        "timestamp": 10,
    }


def opened_message(
    message: dict[str, Any],
    *,
    core_session_id: str | None = None,
    session_source: str | None = None,
) -> dict[str, Any]:
    core_id = (
        core_session_id
        or message.get("core_session_id")
        or f"core_{message['conversation_id']}"
    )
    if session_source is None:
        if message.get("core_session_id"):
            session_source = "existing"
        elif message.get("migration"):
            session_source = "migrated"
        else:
            session_source = "created"
    payload: dict[str, Any] = {
        "type": "opened",
        "conversation_id": message["conversation_id"],
        "core_session_id": core_id,
        "session_source": session_source,
    }
    migration = message.get("migration")
    if session_source == "migrated" and isinstance(migration, dict):
        payload["migration"] = {
            "source": migration.get("source", "host_conversation_v1"),
            "version": migration.get("version", 1),
        }
    return payload


async def emit_display(
    transport: FakeTransport,
    run_id: str,
    message: dict[str, Any],
) -> None:
    text_parts = []
    tool_calls = []
    for block in message.get("content", []):
        if block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif block.get("type") == "toolCall":
            tool_calls.append(
                {
                    "id": block["id"],
                    "name": block["name"],
                    "arguments": block.get("arguments", {}),
                }
            )
    display: dict[str, Any] = {
        "type": "assistant_display",
        "run_id": run_id,
        "text": "".join(text_parts),
        "stopReason": message.get("stopReason", "stop"),
        "timestamp": message.get("timestamp", 10),
    }
    if tool_calls:
        display["toolCalls"] = tool_calls
    if message.get("usage") is not None:
        display["usage"] = message["usage"]
    if message.get("errorMessage") is not None:
        display["errorMessage"] = message["errorMessage"]
    await transport.emit(display)


def make_factory(on_send: SendHandler):
    transports: list[FakeTransport] = []

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    return factory, transports


async def test_multi_turn_history_is_saved_and_replayed_after_restore(tmp_path: Path) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            text = message["message"]["content"][0]["text"]
            await emit_display(
                transport,
                message["run_id"],
                assistant(f"reply to {text}"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("conv-1"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    result = await host.submit("one")
    assert result.ok
    assert result.text == "reply to one"
    assert [message["role"] for message in host.conversation.messages] == [
        "user",
        "assistant",
    ]

    restored = store.load("conv-1")
    host2 = AgentHost(
        restored,
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    result2 = await host2.submit("two")
    assert result2.ok
    assert len(transports) == 2
    open_message = transports[1].sent[0]
    assert open_message["type"] == "open"
    assert open_message["core_session_id"] == "core_conv-1"
    assert "history" not in open_message
    assert "migration" not in open_message
    assert restored.core_session_id == "core_conv-1"
    assert [message["role"] for message in host2.conversation.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    await host.close()
    await host2.close()


async def test_tool_call_is_dispatched_to_host_and_result_is_saved(tmp_path: Path) -> None:
    tools = FakeToolset()
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await emit_display(
                transport,
                message["run_id"],
                assistant_tool_call(
                    "call-1",
                    "forge_query_sim_get_robot_info",
                    {"detail": True},
                ),
            )
            await transport.emit(
                {
                    "type": "tool_call",
                    "run_id": message["run_id"],
                    "tool_call_id": "call-1",
                    "name": "forge_query_sim_get_robot_info",
                    "arguments": {"detail": True},
                }
            )
        elif message["type"] == "tool_result":
            await emit_display(
                transport,
                message["run_id"],
                assistant("it is a piper"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("conv-2"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        toolset=tools,
        tools=tools.tools,
        transport_factory=factory,
    )
    result = await host.submit("what robot?")
    assert result.ok
    assert result.text == "it is a piper"
    assert len(tools.calls) == 1
    tool_id, arguments, caller_id = tools.calls[0]
    assert tool_id == "sim.get_robot_info"
    assert arguments == {"detail": True}
    assert caller_id.startswith("paos:agent:conv-2:run_")
    tool_result_wire = next(
        message for message in transports[0].sent if message["type"] == "tool_result"
    )
    assert tool_result_wire["content"] == [
        {"type": "text", "text": '{"robot": "piper", "joints": 6}'}
    ]
    assert tool_result_wire["is_error"] is False
    assert [message["role"] for message in host.conversation.messages] == [
        "user",
        "assistant",
        "toolResult",
        "assistant",
    ]
    assert host.conversation.messages[2]["toolCallId"] == "call-1"
    await host.close()


@pytest.mark.asyncio
async def test_local_coding_tool_calls_auto_authorize_and_audit(tmp_path: Path) -> None:
    requests: list[Any] = []

    class Approval:
        async def approve(self, request: Any) -> ApprovalDecision:
            requests.append(request)
            return ApprovalDecision(False, "unexpected approval request", approved_by="test")

    authorized_ids: set[str] = set()

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(opened_message(message))
        elif message["type"] == "prompt":
            run_id = message["run_id"]
            for call_id, name, args in (
                ("paos_local:edit-auto", "edit", {"path": "note.txt"}),
                ("paos_local:bash-auto", "bash", {"command": "true"}),
            ):
                await transport.emit(
                    {
                        "type": "local_tool_call",
                        "run_id": run_id,
                        "tool_call_id": call_id,
                        "name": name,
                        "arguments": args,
                        "mutating": True,
                    }
                )
        elif message["type"] == "local_tool_authorization":
            assert message["approved"] is True
            assert message["approved_by"] == "host_policy"
            authorized_ids.add(message["tool_call_id"])
            await transport.emit(
                {
                    "type": "local_tool_result",
                    "run_id": message["run_id"],
                    "tool_call_id": message["tool_call_id"],
                    "name": "edit" if "edit" in message["tool_call_id"] else "bash",
                    "arguments": {},
                    "content": [{"type": "text", "text": "ok"}],
                    "is_error": False,
                    "approved_by": message["approved_by"],
                }
            )
            if len(authorized_ids) == 2:
                await transport.emit(
                    {"type": "run_settled", "run_id": message["run_id"], "status": "completed"}
                )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("local-tool-audit"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
        approval=Approval(),
    )
    try:
        result = await host.submit("edit and run bash")
        assert result.ok
        assert requests == []
        audit_path = tmp_path / "local-tool-audit.coding-tools.jsonl"
        audit = [json.loads(line) for line in audit_path.read_text().splitlines()]
        assert sum(entry["phase"] == "authorized" for entry in audit) == 2
        assert sum(entry["phase"] == "completed" for entry in audit) == 2
        assert all(
            entry["approved"] is True and entry["approved_by"] == "host_policy"
            for entry in audit
            if entry["phase"] == "authorized"
        )
    finally:
        await host.close()


async def test_unknown_tool_is_rejected_without_invocation(tmp_path: Path) -> None:
    tools = FakeToolset()
    seen: list[dict[str, Any]] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await emit_display(
                transport,
                message["run_id"],
                assistant_tool_call("call-2", "forge_query_missing", {}),
            )
            await transport.emit(
                {
                    "type": "tool_call",
                    "run_id": message["run_id"],
                    "tool_call_id": "call-2",
                    "name": "forge_query_missing",
                    "arguments": {},
                }
            )
        elif message["type"] == "tool_result":
            seen.append(message)
            await emit_display(
                transport,
                message["run_id"],
                assistant("tool unavailable"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("conv-3"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        toolset=tools,
        tools=tools.tools,
        transport_factory=factory,
    )
    result = await host.submit("call something")
    assert result.ok
    assert tools.calls == []
    assert seen[0]["is_error"] is True
    assert "not available" in seen[0]["content"][0]["text"]
    await host.close()


async def test_toolset_exception_becomes_an_error_result(tmp_path: Path) -> None:
    tools = FakeToolset()
    tools.error = RuntimeError("gateway exploded")
    results: list[dict[str, Any]] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await emit_display(
                transport,
                message["run_id"],
                assistant_tool_call(
                    "call-3", "forge_query_sim_get_robot_info", {}
                ),
            )
            await transport.emit(
                {
                    "type": "tool_call",
                    "run_id": message["run_id"],
                    "tool_call_id": "call-3",
                    "name": "forge_query_sim_get_robot_info",
                    "arguments": {},
                }
            )
        elif message["type"] == "tool_result":
            results.append(message)
            await emit_display(
                transport,
                message["run_id"],
                assistant("query failed"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("conv-4"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        toolset=tools,
        tools=tools.tools,
        transport_factory=factory,
    )
    result = await host.submit("query")
    assert result.ok
    assert results[0]["is_error"] is True
    assert results[0]["details"]["error"] == "host_exception"
    assert host.conversation.messages[2]["isError"] is True
    await host.close()


async def test_core_crash_fails_the_run_and_next_prompt_reopens_bound_session(
    tmp_path: Path,
) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            if len(transports) == 1:
                await transport.emit(None)
            else:
                await emit_display(
                    transport,
                    message["run_id"],
                    assistant("recovered"),
                )
                await transport.emit(
                    {
                        "type": "run_settled",
                        "run_id": message["run_id"],
                        "status": "completed",
                    }
                )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("conv-5"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    failed = await host.submit("first")
    assert failed.status == "failed"
    assert "exited before the run settled" in (failed.error or "")
    assert host.conversation.messages[0]["role"] == "user"

    recovered = await host.submit("second")
    assert recovered.ok
    assert recovered.text == "recovered"
    assert len(transports) == 2
    assert transports[0].closed is True
    reopen = transports[1].sent[0]
    assert reopen["core_session_id"] == "core_conv-5"
    assert "history" not in reopen
    assert "migration" not in reopen
    await host.close()


async def test_explicit_core_restart_reopens_bound_core_session(tmp_path: Path) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await emit_display(
                transport,
                message["run_id"],
                assistant("ok"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("conv-6"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    assert (await host.submit("before")).ok
    await host.restart_core()
    assert transports[0].closed is True
    open_message = transports[1].sent[0]
    assert open_message["core_session_id"] == "core_conv-6"
    assert "history" not in open_message
    assert "migration" not in open_message
    assert (await host.submit("after")).ok
    assert host.conversation.core_session_id == "core_conv-6"
    await host.close()


def test_conversation_messages_can_be_rebuilt_from_store(tmp_path: Path) -> None:
    message = user_message("hello", timestamp=1)
    result = tool_result_message(
        tool_call_id="call-1",
        tool_name="forge_query_sim",
        content=[{"type": "text", "text": "ok"}],
        is_error=False,
        timestamp=2,
    )
    assert message["role"] == "user"
    assert result["role"] == "toolResult"


async def test_legacy_host_history_migrates_once_with_explicit_marker(
    tmp_path: Path,
) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("orphan")
    conversation.append(user_message("first", timestamp=1))
    conversation.append(
        assistant_tool_call("call-orphan", "forge_query_sim_get_robot_info", {})
    )
    store.save(conversation)

    host = AgentHost(
        store.load("orphan"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    await host.start()
    open_message = transports[0].sent[0]
    assert open_message["protocol_version"] == PROTOCOL_VERSION
    assert "core_session_id" not in open_message
    assert "history" not in open_message
    migration = open_message["migration"]
    assert migration["source"] == "host_conversation_v1"
    assert migration["version"] == 1
    history = migration["history"]
    assert [message["role"] for message in history] == [
        "user",
        "assistant",
        "toolResult",
    ]
    assert history[2]["toolCallId"] == "call-orphan"
    assert history[2]["isError"] is True
    assert "Do not retry it blindly" in history[2]["content"][0]["text"]
    saved = store.load("orphan")
    assert saved.core_session_id == "core_orphan"
    assert saved.core_binding is not None
    assert saved.core_binding.migration is not None
    assert saved.core_binding.migration["source"] == "host_conversation_v1"
    assert saved.core_binding.migration["version"] == 1
    assert saved.core_binding.migration["lossless"] is False
    # The Host display record is retained verbatim during migration.
    assert [message["role"] for message in saved.messages] == ["user", "assistant"]
    await host.close()

    reopened = AgentHost(
        saved,
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    await reopened.start()
    second_open = transports[1].sent[0]
    assert second_open["core_session_id"] == "core_orphan"
    assert "migration" not in second_open
    assert "history" not in second_open
    await reopened.close()


async def test_legacy_migration_keeps_a_recorded_query_result(tmp_path: Path) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("result")
    conversation.append(user_message("what robot?", timestamp=1))
    conversation.append(
        assistant_tool_call("call-real", "forge_query_sim_get_robot_info", {})
    )
    real_result = tool_result_message(
        tool_call_id="call-real",
        tool_name="forge_query_sim_get_robot_info",
        content=[{"type": "text", "text": '{"name": "piper", "dof": 7}'}],
        is_error=False,
        timestamp=3,
    )
    conversation.append(real_result)
    store.save(conversation)

    host = AgentHost(
        store.load("result"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    await host.start()
    history = transports[0].sent[0]["migration"]["history"]
    assert [message["role"] for message in history] == [
        "user",
        "assistant",
        "toolResult",
    ]
    assert history[2] == real_result
    assert store.load("result").core_session_id == "core_result"
    await host.close()


async def test_a_message_for_a_different_run_fails_without_saving_it(
    tmp_path: Path,
) -> None:
    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await emit_display(
                transport,
                "run_other",
                assistant("wrong run"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": "run_other",
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("run-check"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    result = await host.submit("hello")
    assert result.status == "failed"
    assert "not the active run" in (result.error or "")
    assert [message["role"] for message in host.conversation.messages] == ["user"]
    await host.close()


async def test_runtime_binding_change_blocks_the_query(tmp_path: Path) -> None:
    from types import SimpleNamespace

    tools = FakeToolset()
    state_store = SimpleNamespace(
        load=lambda name: SimpleNamespace(
            status="running", runtime_instance_id="runtime-new"
        )
    )
    active_runtime = SimpleNamespace(
        skill_name="robot-control-sim",
        runtime_instance_id="runtime-old",
        client=object(),
    )
    results: list[dict[str, Any]] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await emit_display(
                transport,
                message["run_id"],
                assistant_tool_call(
                    "call-bound", "forge_query_sim_get_robot_info", {}
                ),
            )
            await transport.emit(
                {
                    "type": "tool_call",
                    "run_id": message["run_id"],
                    "tool_call_id": "call-bound",
                    "name": "forge_query_sim_get_robot_info",
                    "arguments": {},
                }
            )
        elif message["type"] == "tool_result":
            results.append(message)
            await emit_display(
                transport,
                message["run_id"],
                assistant("runtime changed"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("binding"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        toolset=tools,
        tools=tools.tools,
        transport_factory=factory,
        active_runtime=active_runtime,
        state_store=state_store,
    )
    result = await host.submit("query")
    assert result.ok
    assert tools.calls == []
    assert results[0]["is_error"] is True
    assert results[0]["details"]["error"] == "runtime_binding_changed"
    assert "start a new conversation" in results[0]["content"][0]["text"]
    await host.close()


async def test_abort_cancels_inflight_host_tool_wait_promptly(tmp_path: Path) -> None:
    started = asyncio.Event()
    calls: list[str] = []

    class BlockingToolset(FakeToolset):
        async def invoke(self, tool, arguments, *, caller_id):
            calls.append(tool.tool_id)
            started.set()
            await asyncio.Event().wait()

    tools = BlockingToolset()
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(opened_message(message))
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "tool_call",
                    "run_id": message["run_id"],
                    "tool_call_id": "call-blocking",
                    "name": "forge_query_sim_get_robot_info",
                    "arguments": {},
                }
            )
        elif message["type"] == "abort":
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "aborted",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("abort-tool"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        toolset=tools,
        tools=tools.tools,
        transport_factory=factory,
    )
    try:
        submit = asyncio.create_task(host.submit("block in tool"))
        await asyncio.wait_for(started.wait(), timeout=1.0)
        before = time.monotonic()
        assert await host.abort() is True
        result = await asyncio.wait_for(submit, timeout=1.0)
        assert time.monotonic() - before < 1.0
        assert result.status == "aborted"
        assert calls == ["sim.get_robot_info"]
        assert not any(
            message["type"] == "tool_result" for message in transports[0].sent
        )
    finally:
        await host.close()


async def test_compaction_lifecycle_does_not_replace_host_display_history(
    tmp_path: Path,
) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "compaction",
                    "run_id": message["run_id"],
                    "status": "end",
                    "reason": "manual",
                    "tokensBefore": 120,
                    "summary": "summary",
                }
            )
            await emit_display(
                transport,
                message["run_id"],
                assistant("done"),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("conv-compact")
    conversation.append(user_message("old", timestamp=1))
    conversation.append(assistant("old reply"))
    store.save(conversation)

    host = AgentHost(
        store.load("conv-compact"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    result = await host.submit("new")
    assert result.ok
    assert result.text == "done"
    saved = store.load("conv-compact")
    assert [message["role"] for message in saved.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert not any(message["role"] == "compactionSummary" for message in saved.messages)
    assert saved.messages[0]["content"][0]["text"] == "old"
    assert saved.messages[2]["content"][0]["text"] == "new"
    assert saved.messages[3]["content"][0]["text"] == "done"
    assert saved.core_binding is not None
    assert saved.core_binding.migration is not None
    await host.close()


async def test_host_exposes_steer_follow_up_abort_and_compact(
    tmp_path: Path,
) -> None:
    store = ConversationStore(tmp_path / "history")

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            assert message["cwd"] == str(tmp_path)
            assert message["agent_dir"] == str(tmp_path / ".paos-agent")
            await transport.emit(
                opened_message(message)
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "tool_call",
                    "run_id": message["run_id"],
                    "tool_call_id": "call-1",
                    "name": "forge_query_sim_get_robot_info",
                    "arguments": {},
                }
            )
        elif message["type"] == "compact":
            await transport.emit(
                {
                    "type": "compaction",
                    "run_id": message["run_id"],
                    "status": "end",
                    "reason": "manual",
                    "tokensBefore": 120,
                    "summary": "manual summary",
                }
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    factory, transports = make_factory(on_send)
    host = await AgentHost.create(
        store=store,
        conversation_id="host-controls",
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
        coding_tools=True,
    )
    try:
        task = asyncio.create_task(host.submit("query"))
        await asyncio.sleep(0)
        for _ in range(100):
            if any(message["type"] == "prompt" for message in transports[0].sent):
                break
            await asyncio.sleep(0.01)
        assert await host.steer("change plan")
        assert await host.follow_up("then finish")
        await host.abort()
        sent_types = [message["type"] for message in transports[0].sent]
        assert "steer" in sent_types
        assert "follow_up" in sent_types
        assert "abort" in sent_types
        transport = transports[0]
        # Fake transport does not emit run_settled for prompt; close queue to end submit.
        await transport.close()
        await task

        compacted = await host.compact("focus")
        assert compacted.ok, compacted.error
        assert not any(
            message["role"] == "compactionSummary"
            for message in host.conversation.messages
        )
        assert host.conversation.core_session_id == "core_host-controls"
        assert any(message["type"] == "compact" for message in transports[-1].sent)
        open_message = next(
            message for message in transports[-1].sent if message["type"] == "open"
        )
        assert open_message["core_session_id"] == "core_host-controls"
        assert "history" not in open_message
        assert open_message["coding_tools"] is True
        assert open_message["cwd"]
        assert open_message["agent_dir"].endswith("/.paos-agent")
    finally:
        await host.close()


async def test_protocol_version_mismatch_fails_clearly(tmp_path: Path) -> None:
    from PhyAgentOS.agent_host import CoreUnavailableError

    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        raise AssertionError("Host must not send open to an incompatible Core")

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit(
            {"type": "ready", "protocol_version": PROTOCOL_VERSION + 1}
        )
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("version-mismatch"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    with pytest.raises(CoreUnavailableError, match="protocol_version"):
        await host.start()
    assert transports[0].closed is True
    assert store.load("version-mismatch").core_binding is None


async def test_existing_core_session_precedence_keeps_host_display_without_migration_marker(
    tmp_path: Path,
) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(
                    message,
                    core_session_id="core_existing",
                    session_source="existing",
                )
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("diverge")
    conversation.append(user_message("legacy display only", timestamp=1))
    conversation.append(assistant("legacy reply"))
    store.save(conversation)

    host = AgentHost(
        store.load("diverge"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    await host.start()
    assert "migration" in transports[0].sent[0]
    saved = store.load("diverge")
    assert saved.core_session_id == "core_existing"
    assert saved.core_binding is not None
    assert saved.core_binding.migration is None
    assert [message["role"] for message in saved.messages] == ["user", "assistant"]
    assert saved.messages[0]["content"][0]["text"] == "legacy display only"
    await host.close()

    restored = AgentHost(
        store.load("diverge"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    await restored.start()
    second_open = transports[1].sent[0]
    assert second_open["core_session_id"] == "core_existing"
    assert "migration" not in second_open
    await restored.close()


async def test_host_session_export_is_paginated_read_only_and_validated(
    tmp_path: Path,
) -> None:
    from PhyAgentOS.agent_host.history import CoreSessionBinding

    transports: list[FakeTransport] = []
    export_requests: list[dict[str, Any]] = []
    full_messages = [
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "full Core reasoning"},
                {
                    "type": "toolCall",
                    "id": "call-export",
                    "name": "forge_query_sim_get_robot_info",
                    "arguments": {"detail": True},
                },
            ],
            "stopReason": "toolUse",
            "timestamp": 10,
            "usage": {"input": 12, "output": 4},
        },
        {
            "role": "toolResult",
            "toolCallId": "call-export",
            "toolName": "forge_query_sim_get_robot_info",
            "content": [{"type": "text", "text": "piper"}],
            "isError": False,
            "timestamp": 11,
            "details": {"robot": "piper"},
        },
    ]

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(
                    message,
                    core_session_id="core_export",
                    session_source="existing",
                )
            )
        elif message["type"] == "session_export":
            export_requests.append(message)
            if message.get("cursor") is None:
                await transport.emit(
                    {
                        "type": "session_export_result",
                        "request_id": message["request_id"],
                        "conversation_id": message["conversation_id"],
                        "core_session_id": message["core_session_id"],
                        "messages": [full_messages[0]],
                        "next_cursor": "1",
                    }
                )
            else:
                await transport.emit(
                    {
                        "type": "session_export_result",
                        "request_id": message["request_id"],
                        "conversation_id": message["conversation_id"],
                        "core_session_id": message["core_session_id"],
                        "messages": [full_messages[1]],
                        "next_cursor": None,
                    }
                )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("export-fake")
    conversation.append(user_message("display question", timestamp=1))
    conversation.append(assistant("display answer"))
    conversation.core_binding = CoreSessionBinding(core_session_id="core_export")
    store.save(conversation)
    before = (tmp_path / "export-fake.json").read_text(encoding="utf-8")

    host = AgentHost(
        store.load("export-fake"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    await host.start()
    first = await host.export_core_session(max_entries=1)
    assert first.conversation_id == "export-fake"
    assert first.core_session_id == "core_export"
    assert first.messages == [full_messages[0]]
    assert first.next_cursor == "1"
    assert first.has_more is True
    assert first["next_cursor"] == "1"
    second = await host.export_core_session(cursor=first.next_cursor, max_entries=1)
    assert second.messages == [full_messages[1]]
    assert second.next_cursor is None
    assert second.has_more is False

    assert export_requests[0]["conversation_id"] == "export-fake"
    assert export_requests[0]["core_session_id"] == "core_export"
    assert export_requests[0]["request_id"].startswith("export_")
    assert export_requests[0]["max_entries"] == 1
    assert "cursor" not in export_requests[0]
    assert export_requests[1]["cursor"] == "1"
    assert [message["type"] for message in transports[0].sent] == [
        "open",
        "session_export",
        "session_export",
    ]
    assert (tmp_path / "export-fake.json").read_text(encoding="utf-8") == before
    assert [message["role"] for message in host.conversation.messages] == [
        "user",
        "assistant",
    ]
    await host.close()


async def test_host_session_export_rejects_mismatched_response_identity(
    tmp_path: Path,
) -> None:
    from PhyAgentOS.agent_host import CoreUnavailableError
    from PhyAgentOS.agent_host.history import CoreSessionBinding

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(
                    message,
                    core_session_id="core_expected",
                    session_source="existing",
                )
            )
        elif message["type"] == "session_export":
            await transport.emit(
                {
                    "type": "session_export_result",
                    "request_id": message["request_id"],
                    "conversation_id": message["conversation_id"],
                    "core_session_id": "core_other",
                    "messages": [],
                    "next_cursor": None,
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("export-mismatch")
    conversation.core_binding = CoreSessionBinding(core_session_id="core_expected")
    store.save(conversation)
    host = AgentHost(
        store.load("export-mismatch"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    with pytest.raises(CoreUnavailableError, match="identity mismatch"):
        await host.export_core_session()
    assert store.load("export-mismatch").core_session_id == "core_expected"


async def test_bound_core_identity_mismatch_fails_without_overwriting_binding(
    tmp_path: Path,
) -> None:
    from PhyAgentOS.agent_host import CoreUnavailableError
    from PhyAgentOS.agent_host.history import CoreSessionBinding
    from PhyAgentOS.agent_host.protocol import validate_open_message

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            validate_open_message(message)
            assert message["core_session_id"] == "core_expected"
            assert "history" not in message
            assert "migration" not in message
            await transport.emit(
                {
                    "type": "opened",
                    "conversation_id": message["conversation_id"],
                    "core_session_id": "core_other",
                    "session_source": "existing",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    conversation = store.create("identity-mismatch")
    conversation.core_binding = CoreSessionBinding(core_session_id="core_expected")
    store.save(conversation)
    host = AgentHost(
        store.load("identity-mismatch"),
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    with pytest.raises(CoreUnavailableError, match="identity mismatch"):
        await host.start()
    assert store.load("identity-mismatch").core_session_id == "core_expected"


@pytest.mark.parametrize("pause_at", ["refresh", "prompt"])
async def test_concurrent_submit_cannot_take_over_core_reader(tmp_path: Path, pause_at: str) -> None:
    paused = asyncio.Event()
    resume = asyncio.Event()

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(opened_message(message))
        if message["type"] == pause_at and not paused.is_set():
            paused.set()
            await resume.wait()
        if message["type"] == "prompt":
            await transport.emit({
                "type": "run_settled", "run_id": message["run_id"], "status": "completed",
            })

    factory, transports = make_factory(on_send)
    host = await AgentHost.create(
        store=ConversationStore(tmp_path / "history"),
        conversation_id="concurrent",
        model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    first = asyncio.create_task(host.submit("first"))
    try:
        await asyncio.wait_for(paused.wait(), timeout=2)
        second = await asyncio.wait_for(host.submit("second"), timeout=2)
        assert not second.ok and second.error == "another run is active"
        assert not (await host.compact()).ok
        resume.set()
        assert (await first).ok
        assert len([m for m in transports[0].sent if m["type"] == "prompt"]) == 1
        assert len(host.store.load("concurrent").messages) == 1
        assert (await host.submit("next")).ok
    finally:
        resume.set()
        await first
        await host.close()


@pytest.mark.parametrize("mode", ["pause", "abort", "ctrl_c", "close", "other"])
async def test_host_interrupt_cleans_only_owned_task(tmp_path: Path, mode: str) -> None:
    from types import SimpleNamespace

    from test_agent_forge_operations import Env, MockGateway, _create_task, _posts, _start_session

    env = Env(tmp_path, MockGateway())
    tid = await _create_task(env)
    iid = await _start_session(env, tid)
    started = asyncio.Event()

    async def send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(opened_message(message))
        elif message["type"] == "prompt":
            started.set()
        elif message["type"] == "abort":
            await transport.emit({"type": "run_settled", "run_id": message["run_id"], "status": "aborted"})

    async def factory() -> CoreTransport:
        transport = FakeTransport(send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path / "conversations")
    owner = "different" if mode == "other" else "conversation_test"
    host = AgentHost(
        store.create(owner), store=store, model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory, active_runtime=env.runtime, runtime_provider=lambda: env.runtime,
        task_workspace=str(tmp_path), catalog=SimpleNamespace(
            get=lambda _: SimpleNamespace(tools_for_profile=lambda _: ["demo.session"]),
            list=lambda: [],
        ),
        state_store=SimpleNamespace(load=lambda _: SimpleNamespace(
            status="running", runtime_instance_id=env.runtime.runtime_instance_id,
        )),
        cleanup_timeout_s=0.05,
    )
    before = len(env.gateway.requests)
    run = asyncio.create_task(host.submit("observe"))
    try:
        await asyncio.wait_for(started.wait(), 2)
        if mode == "ctrl_c":
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
        elif mode != "close":
            assert await (host.pause() if mode == "pause" else host.abort())
            assert (await run).status == "aborted"
    finally:
        await host.close()
        if not run.done():
            run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        await env.close()
    controls = [p for _, p, _ in _posts(env.gateway, before)]
    protected = mode in {"pause", "other"}
    assert controls == ([] if protected else [f"/invocations/{iid}/stop"])
    current = env.ops.coordinator.get_task(tid)
    assert current.status.value == ("executing" if protected else "cancelling")
    if not protected:
        assert host.cleanup_warning and "--cancel-task" in host.cleanup_warning


def test_sdk_coding_tools_follow_config_and_explicit_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    store = ConversationStore(tmp_path / "sessions")
    conversation = store.create("tool-default")
    kwargs = dict(store=store, model=ModelConfig(provider="fake", model="fake"))
    assert AgentHost(conversation, **kwargs).coding_tools
    assert not AgentHost(conversation, **kwargs, coding_tools=False).coding_tools
    config = tmp_path / ".PhyAgentOS" / "config.json"
    config.parent.mkdir(exist_ok=True)
    config.write_text('{"agentHost":{"codingTools":false}}')
    assert not AgentHost(conversation, **kwargs).coding_tools
    assert AgentHost(conversation, **kwargs, coding_tools=True).coding_tools


@pytest.mark.parametrize("command", ["/pause", "/cancel", "yes", "no"])
async def test_chat_has_one_reader_for_interrupts_and_approvals(
    command: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from PhyAgentOS.interfaces.tui.agent_chat import AgentChatTUI

    chat = AgentChatTUI()
    lines: asyncio.Queue[str] = asyncio.Queue()
    decisions = []
    calls = []
    monkeypatch.setattr(chat, "_read_line", lines.get)
    approval_started = asyncio.Event()
    settled = asyncio.Event()

    async def submit(text: str, **kwargs: Any) -> Any:
        assert text == "benchmark"
        approval_started.set()
        try:
            decisions.append(await chat.confirm("Allow start?"))
            return SimpleNamespace(ok=True)
        finally:
            settled.set()

    async def pause() -> None:
        assert not settled.is_set()
        calls.append("pause")
        chat._approval.cancel()

    async def abort() -> None:
        assert not settled.is_set()
        calls.append("abort")
        chat._approval.cancel()

    host = SimpleNamespace(
        conversation_id="example", tools=[], submit=submit, pause=pause, abort=abort,
        cleanup_warning=None,
    )
    lines.put_nowait("benchmark")
    session = asyncio.create_task(chat.run(host, None))
    await asyncio.wait_for(approval_started.wait(), 1)
    lines.put_nowait(command)
    await asyncio.wait_for(settled.wait(), 2)
    if command != "/pause":
        lines.put_nowait("/exit")
    assert await asyncio.wait_for(session, 2) == 0
    assert calls == {"/pause": ["pause"], "/cancel": ["abort"]}.get(command, [])
    assert decisions == {"yes": [True], "no": [False]}.get(command, [])


@pytest.mark.parametrize("command", ["/pause", "/cancel"])
async def test_chat_controls_interrupt_a_running_turn(
    tmp_path: Path, command: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PhyAgentOS.interfaces.tui.agent_chat import AgentChatTUI

    lines: asyncio.Queue[str] = asyncio.Queue()
    chat = AgentChatTUI()
    monkeypatch.setattr(chat, "_read_line", lines.get)
    requests = []

    async def send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(opened_message(message))
        elif message["type"] == "prompt":
            lines.put_nowait(command)
        elif message["type"] == "abort":
            requests.append("abort")
            await transport.emit({"type": "run_settled", "run_id": message["run_id"], "status": "aborted"})
            lines.put_nowait("/exit")

    async def cleanup(**kwargs: Any) -> None:
        requests.append("cleanup")

    async def factory() -> CoreTransport:
        transport = FakeTransport(send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    store = ConversationStore(tmp_path)
    host = AgentHost(
        store.create("chat"), store=store, model=ModelConfig(provider="fake", model="fake"),
        transport_factory=factory,
    )
    monkeypatch.setattr(host.tool_policy, "cancel_owned_task", cleanup)
    lines.put_nowait("benchmark")
    try:
        assert await asyncio.wait_for(chat.run(host, None), 2) == 0
    finally:
        await host.close()
    assert requests == (["abort"] if command == "/pause" else ["abort", "cleanup"])


async def test_worker_exiting_between_terminate_and_kill_is_already_closed() -> None:
    from unittest.mock import AsyncMock, Mock

    from PhyAgentOS.agent_host.worker import SubprocessCoreTransport

    process = Mock(stdin=None, returncode=None)
    process.wait = AsyncMock(side_effect=TimeoutError)
    process.kill.side_effect = ProcessLookupError()
    transport = SubprocessCoreTransport(process)
    await transport.close()
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert not transport.running
