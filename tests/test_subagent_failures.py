"""A subagent must not announce a failed or unfinished task as successful."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from PhyAgentOS.agent.subagent import SubagentManager
from PhyAgentOS.bus.queue import MessageBus
from PhyAgentOS.providers.base import LLMProvider, LLMResponse, ToolCallRequest


async def _run(tmp_path: Path, *responses: LLMResponse | Exception) -> str:
    provider = AsyncMock(spec=LLMProvider)
    provider.chat_with_retry.side_effect = responses
    bus = MessageBus()
    manager = SubagentManager(provider, workspace=tmp_path, bus=bus, model="stub")
    await manager.spawn("inspect workspace", label="inspect", origin_chat_id="parent")

    message = await asyncio.wait_for(bus.consume_inbound(), timeout=2)
    assert (message.channel, message.sender_id, message.chat_id) == ("system", "subagent", "cli:parent")
    assert bus.inbound_size == 0
    assert provider.chat_with_retry.await_count == len(responses)
    return message.content


def _tool_round(index: int) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=[ToolCallRequest(id=str(index), name="list_dir", arguments={"path": "."})],
        finish_reason="tool_calls",
    )


@pytest.mark.parametrize("response,detail", [
    (LLMResponse(content="model unavailable", finish_reason="error"), "model unavailable"),
    (LLMResponse(content=None, finish_reason="error"), "provider returned no detail"),
    (RuntimeError("provider raised"), "provider raised"),
])
async def test_subagent_reports_provider_failures(tmp_path: Path, response, detail: str) -> None:
    message = await _run(tmp_path, response)
    assert message.startswith("[Subagent 'inspect' failed]")
    assert detail in message


async def test_error_after_tool_round_does_not_execute_attached_calls(tmp_path: Path) -> None:
    error = LLMResponse(
        content="request rejected", finish_reason="error",
        tool_calls=[ToolCallRequest(
            id="bad", name="write_file", arguments={"path": "unexpected.txt", "content": "bad"},
        )],
    )
    message = await _run(tmp_path, _tool_round(1), error)
    assert not (tmp_path / "unexpected.txt").exists()
    assert message.startswith("[Subagent 'inspect' failed]")
    assert "request rejected" in message


async def test_subagent_reports_exhausted_tool_iterations(tmp_path: Path) -> None:
    message = await _run(tmp_path, *(_tool_round(i) for i in range(15)))
    assert message.startswith("[Subagent 'inspect' failed]")
    assert "15" in message and "iteration" in message
    assert "Task completed" not in message


async def test_final_allowed_iteration_can_still_succeed(tmp_path: Path) -> None:
    rounds = [_tool_round(i) for i in range(14)]
    message = await _run(tmp_path, *rounds, LLMResponse(content="inspection complete"))
    assert message.startswith("[Subagent 'inspect' completed successfully]")
    assert "inspection complete" in message


@pytest.mark.parametrize("content", [None, ""])
async def test_normal_stop_without_text_is_not_iteration_exhaustion(tmp_path: Path, content) -> None:
    message = await _run(tmp_path, LLMResponse(content=content))
    assert message.startswith("[Subagent 'inspect' completed successfully]")
