from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host import (
    PROTOCOL_VERSION,
    AgentHost,
    ConversationStore,
    ModelConfig,
)
from PhyAgentOS.agent_host.protocol import tool_result_message, user_message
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
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            text = message["message"]["content"][0]["text"]
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant(f"reply to {text}"),
                }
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
    assert [message["role"] for message in open_message["history"]] == [
        "user",
        "assistant",
    ]
    assert open_message["history"][0]["content"][0]["text"] == "one"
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
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant_tool_call(
                        "call-1",
                        "forge_query_sim_get_robot_info",
                        {"detail": True},
                    ),
                }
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
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant("it is a piper"),
                }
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


async def test_unknown_tool_is_rejected_without_invocation(tmp_path: Path) -> None:
    tools = FakeToolset()
    seen: list[dict[str, Any]] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant_tool_call("call-2", "forge_query_missing", {}),
                }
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
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant("tool unavailable"),
                }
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
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant_tool_call(
                        "call-3", "forge_query_sim_get_robot_info", {}
                    ),
                }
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
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant("query failed"),
                }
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


async def test_core_crash_fails_the_run_and_next_prompt_replays_history(
    tmp_path: Path,
) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            if len(transports) == 1:
                await transport.emit(None)
            else:
                await transport.emit(
                    {
                        "type": "message",
                        "run_id": message["run_id"],
                        "message": assistant("recovered"),
                    }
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
    history = transports[1].sent[0]["history"]
    assert [message["role"] for message in history] == ["user"]
    assert history[0]["content"][0]["text"] == "first"
    await host.close()


async def test_explicit_core_restart_reopens_with_host_history(tmp_path: Path) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant("ok"),
                }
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
    assert [message["role"] for message in open_message["history"]] == [
        "user",
        "assistant",
    ]
    assert (await host.submit("after")).ok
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


async def test_open_projection_pairs_a_missing_tool_result_and_saves_it(
    tmp_path: Path,
) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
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
    history = transports[0].sent[0]["history"]
    assert [message["role"] for message in history] == [
        "user",
        "assistant",
        "toolResult",
    ]
    assert history[2]["toolCallId"] == "call-orphan"
    assert history[2]["isError"] is True
    assert "Do not retry it blindly" in history[2]["content"][0]["text"]
    saved = store.load("orphan").messages
    assert [message["role"] for message in saved] == ["user", "assistant", "toolResult"]
    await host.close()


async def test_open_projection_keeps_a_recorded_query_result(tmp_path: Path) -> None:
    transports: list[FakeTransport] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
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
    history = transports[0].sent[0]["history"]
    assert [message["role"] for message in history] == [
        "user",
        "assistant",
        "toolResult",
    ]
    assert history[2] == real_result
    await host.close()


async def test_a_message_for_a_different_run_fails_without_saving_it(
    tmp_path: Path,
) -> None:
    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "message",
                    "run_id": "run_other",
                    "message": assistant("wrong run"),
                }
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
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant_tool_call(
                        "call-bound", "forge_query_sim_get_robot_info", {}
                    ),
                }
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
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant("runtime changed"),
                }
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


async def test_history_compacted_message_replaces_saved_history(tmp_path: Path) -> None:
    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                {"type": "opened", "conversation_id": message["conversation_id"]}
            )
        elif message["type"] == "prompt":
            await transport.emit(
                {
                    "type": "history_compacted",
                    "run_id": message["run_id"],
                    "messages": [
                        {
                            "role": "compactionSummary",
                            "summary": "summary",
                            "tokensBefore": 120,
                            "timestamp": 20,
                        },
                        {**assistant("kept reply"), "timestamp": 21},
                        message["message"],
                    ],
                }
            )
            await transport.emit(
                {
                    "type": "message",
                    "run_id": message["run_id"],
                    "message": assistant("done"),
                }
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
        "compactionSummary",
        "assistant",
        "user",
        "assistant",
    ]
    assert saved.messages[0]["summary"] == "summary"
    assert saved.messages[2]["content"][0]["text"] == "new"
    assert saved.messages[3]["content"][0]["text"] == "done"
    await host.close()
