"""Subagent cancellation and announcements follow the originating conversation."""

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from PhyAgentOS.agent.loop import AgentLoop
from PhyAgentOS.bus.events import InboundMessage
from PhyAgentOS.bus.queue import MessageBus
from PhyAgentOS.providers.base import LLMResponse, ToolCallRequest


class _Provider:
    """Delegate from the parent and let each child wait for an explicit result."""

    def __init__(self):
        self.started: asyncio.Queue[asyncio.Future[LLMResponse]] = asyncio.Queue()

    def estimate_prompt_tokens(self, messages, tools, model):
        return 100, "stub"

    async def chat_with_retry(self, messages, **kwargs) -> LLMResponse:
        last = messages[-1]
        if last["role"] == "tool":
            return LLMResponse(content="Started")
        if last["content"] == "background job":
            result = asyncio.get_running_loop().create_future()
            self.started.put_nowait(result)
            return await result
        if "[Subagent '" in last["content"]:
            return LLMResponse(content="Summary")
        return LLMResponse(
            content="",
            tool_calls=[ToolCallRequest(id="call", name="spawn", arguments={"task": "background job"})],
            finish_reason="tool_calls",
        )


@pytest.fixture
def loop(tmp_path: Path) -> AgentLoop:
    return AgentLoop(bus=MessageBus(), provider=_Provider(), workspace=tmp_path, model="stub")


async def _start(loop: AgentLoop, msg: InboundMessage) -> asyncio.Future[LLMResponse]:
    await loop._process_message(msg, on_progress=AsyncMock())
    return await asyncio.wait_for(loop.provider.started.get(), timeout=2)


async def test_stop_cancels_only_the_originating_slack_thread(loop: AgentLoop) -> None:
    def thread(ts: str) -> InboundMessage:
        return InboundMessage(
            channel="slack", chat_id="room", sender_id="user", content="delegate",
            session_key_override=f"slack:room:{ts}",
            metadata={"slack": {"thread_ts": ts, "channel_type": "channel", "event": {"text": "raw"}}},
        )

    first, second = thread("1.0"), thread("2.0")
    a = await _start(loop, first)
    b = await _start(loop, second)
    second.metadata["slack"]["thread_ts"] = "changed"

    await loop._handle_stop(replace(first, content="/stop"))
    stopped = await asyncio.wait_for(loop.bus.consume_outbound(), timeout=2)
    assert a.cancelled() and not b.done()
    assert stopped.metadata == {"slack": {"thread_ts": "1.0", "channel_type": "channel"}}

    b.set_result(LLMResponse(content="child result"))
    announcement = await asyncio.wait_for(loop.bus.consume_inbound(), timeout=2)
    assert announcement.session_key == second.session_key
    assert announcement.metadata == {"slack": {"thread_ts": "2.0", "channel_type": "channel"}}
    assert "child result" in announcement.content
    assert loop.bus.inbound_size == 0

    await loop._dispatch(announcement)
    reply = await asyncio.wait_for(loop.bus.consume_outbound(), timeout=2)
    assert (reply.channel, reply.chat_id, reply.content) == ("slack", "room", "Summary")
    assert reply.metadata == announcement.metadata
    assert loop.sessions.get_or_create(second.session_key).messages[-1]["content"] == "Summary"
    assert loop.sessions.get_or_create(first.session_key).messages[-1]["content"] == "Started"
    assert not loop.sessions.get_or_create("slack:room").messages


@pytest.mark.parametrize("system", [False, True])
async def test_failed_subagent_reports_to_the_telegram_topic(loop: AgentLoop, system: bool) -> None:
    msg = InboundMessage(
        channel="system" if system else "telegram",
        chat_id="telegram:42" if system else "42",
        sender_id="user", content="delegate", session_key_override="telegram:42:topic:7",
        metadata={"message_id": 10, "message_thread_id": 7, "user_id": 12, "agent_task_id": "other"},
    )
    child = await _start(loop, msg)
    msg.metadata["message_thread_id"] = 8
    child.set_exception(RuntimeError("child failed"))
    announcement = await asyncio.wait_for(loop.bus.consume_inbound(), timeout=2)
    assert announcement.session_key == msg.session_key
    assert announcement.metadata == {"message_id": 10, "message_thread_id": 7}
    assert "child failed" in announcement.content
    reply = await loop._process_message(announcement)
    assert (reply.channel, reply.chat_id) == ("telegram", "42")
    assert reply.metadata == announcement.metadata


async def test_matrix_reply_keeps_the_thread_without_copying_room_metadata(loop: AgentLoop) -> None:
    from PhyAgentOS.config.schema import MatrixConfig

    matrix = pytest.importorskip("PhyAgentOS.channels.matrix", exc_type=ImportError)
    channel = matrix.MatrixChannel(MatrixConfig(allow_from=["@alice:example"]), loop.bus)
    room = SimpleNamespace(room_id="!room:example", display_name="room")
    event = SimpleNamespace(
        sender="@alice:example", body="delegate", event_id="$request",
        source={"content": {"m.relates_to": {"rel_type": "m.thread", "event_id": "$root"}}},
    )
    await channel._on_message(room, event)
    msg = await asyncio.wait_for(loop.bus.consume_inbound(), timeout=2)
    child = await _start(loop, msg)
    child.set_result(LLMResponse(content="completed"))
    announcement = await asyncio.wait_for(loop.bus.consume_inbound(), timeout=2)
    reply = await loop._process_message(announcement)

    channel.client = AsyncMock()
    await channel.send(reply)
    sent = channel.client.room_send.await_args.kwargs
    assert sent["room_id"] == room.room_id
    assert sent["content"]["m.relates_to"] == {
        "rel_type": "m.thread", "event_id": "$root",
        "m.in_reply_to": {"event_id": "$request"}, "is_falling_back": True,
    }
    assert reply.metadata == {"thread_root_event_id": "$root", "thread_reply_to_event_id": "$request"}


@pytest.mark.parametrize("has_context", [False, True])
def test_custom_spawn_tool_keeps_its_original_context_contract(loop: AgentLoop, has_context: bool) -> None:
    tool = SimpleNamespace(name="spawn")
    if has_context:
        tool.set_context = Mock()
    loop.tools.register(tool)
    loop._set_tool_context("cli", "direct", session_key="cli:custom")
    if has_context:
        tool.set_context.assert_called_once_with("cli", "direct")


@pytest.mark.parametrize("key", ["cli:direct", "cli:custom"])
async def test_cli_announcement_uses_the_parent_session(loop: AgentLoop, key: str) -> None:
    await loop.process_direct("delegate", session_key=key, on_progress=AsyncMock())
    child = await asyncio.wait_for(loop.provider.started.get(), timeout=2)
    child.set_result(LLMResponse(content="completed"))
    announcement = await asyncio.wait_for(loop.bus.consume_inbound(), timeout=2)
    assert (announcement.channel, announcement.chat_id) == ("system", "cli:direct")
    assert announcement.metadata == {}
    reply = await loop._process_message(announcement)
    assert (reply.channel, reply.chat_id) == ("cli", "direct")
    assert loop.sessions.get_or_create(key).messages[-1]["content"] == "Summary"


async def test_overlapping_direct_turns_keep_separate_spawn_contexts(loop: AgentLoop) -> None:
    # Direct callers can overlap, unlike the serialized bus dispatch. Hold each
    # turn at its tool hint until both have set up their tool context.
    ready = asyncio.Barrier(2)

    async def progress(*args, **kwargs):
        await ready.wait()

    keys = ("cli:first", "cli:second")
    async with asyncio.timeout(3):
        await asyncio.gather(*(
            loop.process_direct("delegate", session_key=key, on_progress=progress)
            for key in keys
        ))
        for _ in keys:
            child = await loop.provider.started.get()
            child.set_result(LLMResponse(content="completed"))
        origins = {(await loop.bus.consume_inbound()).session_key for _ in keys}
    assert origins == set(keys)
