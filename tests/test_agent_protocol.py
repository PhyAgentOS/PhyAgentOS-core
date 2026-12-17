from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host.history import (
    Conversation,
    ConversationStore,
    HistoryError,
    normalize_history_for_model,
)
from PhyAgentOS.agent_host.protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
    decode_message,
    encode_message,
    tool_result_message,
    user_message,
    validate_core_message,
    validate_history_message,
)


def test_protocol_roundtrip_and_validation() -> None:
    message = {
        "type": "open",
        "protocol_version": PROTOCOL_VERSION,
        "conversation_id": "conv-1",
        "system_prompt": "system",
        "history": [user_message("earlier", timestamp=1)],
        "tools": [],
        "model": {"provider": "fake", "model": "fake"},
    }
    assert decode_message(encode_message(message)) == message

    with pytest.raises(ProtocolError, match="unsupported protocol_version"):
        validate_core_message({"type": "ready", "protocol_version": 9})
    with pytest.raises(ProtocolError, match="unknown Core message type"):
        validate_core_message({"type": "surprise"})
    with pytest.raises(ProtocolError, match="run_settled.status"):
        validate_core_message({"type": "run_settled", "run_id": "r", "status": "maybe"})


def test_history_compacted_message_validation() -> None:
    message = {
        "type": "history_compacted",
        "run_id": "r",
        "messages": [user_message("summary", timestamp=1)],
    }
    assert validate_core_message(message) == message
    with pytest.raises(ProtocolError, match="non-empty"):
        validate_core_message({**message, "messages": []})
    with pytest.raises(ProtocolError, match="role"):
        validate_core_message(
            {
                **message,
                "messages": [
                    {
                        "role": "system",
                        "content": [{"type": "text", "text": "x"}],
                        "timestamp": 1,
                    }
                ],
            }
        )


def test_compaction_summary_history_message_validation() -> None:
    summary = {
        "role": "compactionSummary",
        "summary": "## Goal\n- test",
        "tokensBefore": 800000,
        "timestamp": 1,
    }
    assert validate_history_message(summary) == summary
    with pytest.raises(ProtocolError, match="summary"):
        validate_history_message({**summary, "summary": ""})
    with pytest.raises(ProtocolError, match="tokensBefore"):
        validate_history_message({**summary, "tokensBefore": "many"})


def test_history_message_validation_covers_tool_results() -> None:
    message = tool_result_message(
        tool_call_id="call-1",
        tool_name="forge_query_sim",
        content=[{"type": "text", "text": "piper"}],
        is_error=False,
        timestamp=2,
    )
    assert validate_history_message(message) == message
    with pytest.raises(ProtocolError, match="isError"):
        validate_history_message({**message, "isError": "no"})
    with pytest.raises(ProtocolError, match="toolCallId"):
        validate_history_message({**message, "toolCallId": ""})


def test_history_message_validation_accepts_image_blocks() -> None:
    image = {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}
    message = tool_result_message(
        tool_call_id="call-image",
        tool_name="image",
        content=[{"type": "text", "text": "loaded"}, image],
        is_error=False,
        timestamp=2,
    )
    assert validate_history_message(message) == message
    user = {
        "role": "user",
        "content": [{"type": "text", "text": "look"}, image],
        "timestamp": 3,
    }
    assert validate_history_message(user) == user

    with pytest.raises(ProtocolError, match="mimeType"):
        validate_history_message(
            {
                **message,
                "content": [{"type": "image", "data": "aGVsbG8="}],
            }
        )
    with pytest.raises(ProtocolError, match="data"):
        validate_history_message(
            {
                **message,
                "content": [{"type": "image", "mimeType": "image/png"}],
            }
        )
    with pytest.raises(ProtocolError, match="text and image"):
        validate_history_message({**message, "content": [{"type": "audio", "data": "x"}]})


def test_conversation_store_round_trips_image_blocks(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = store.create("conv-image")
    image = {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}
    conversation.append(user_message("look", timestamp=1))
    conversation.append(
        tool_result_message(
            tool_call_id="call-image",
            tool_name="image",
            content=[{"type": "text", "text": "loaded"}, image],
            is_error=False,
            timestamp=2,
        )
    )
    store.save(conversation)

    restored = store.load("conv-image")
    assert restored.messages[1]["content"][1] == image


def test_conversation_store_round_trips_and_rejects_bad_ids(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = store.create("conv-1")
    conversation.append(user_message("hello", timestamp=1))
    conversation.append(
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "hi"}],
            "stopReason": "stop",
            "timestamp": 2,
        }
    )
    store.save(conversation)

    restored = store.load("conv-1")
    assert restored.conversation_id == "conv-1"
    assert [message["role"] for message in restored.messages] == ["user", "assistant"]
    assert store.list_ids() == ["conv-1"]
    raw = json.loads((tmp_path / "conv-1.json").read_text(encoding="utf-8"))
    assert raw["version"] == 1

    with pytest.raises(HistoryError, match="conversation_id"):
        store.load("../escape")
    with pytest.raises(HistoryError, match="already exists"):
        store.create("conv-1")


def test_conversation_store_reports_corrupt_history(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(HistoryError, match="cannot read conversation"):
        store.load("broken")


def test_conversation_history_is_one_persistent_source(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = Conversation(conversation_id="conv-2")
    conversation.append(user_message("one", timestamp=1))
    store.save(conversation)
    loaded = store.load("conv-2")
    loaded.append(user_message("two", timestamp=2))
    store.save(loaded)
    assert len(store.load("conv-2").messages) == 2


def test_normalization_pairs_missing_tool_calls_and_keeps_real_results() -> None:
    assistant_call = {
        "role": "assistant",
        "content": [
            {"type": "toolCall", "id": "call-missing", "name": "sim.query", "arguments": {}}
        ],
        "stopReason": "toolUse",
        "timestamp": 2,
    }
    real_result = tool_result_message(
        tool_call_id="call-real",
        tool_name="sim.query",
        content=[{"type": "text", "text": '{"name": "piper", "dof": 7}'}],
        is_error=False,
        timestamp=3,
    )
    messages = [
        user_message("first", timestamp=1),
        assistant_call,
        user_message("recovered question", timestamp=4),
        {
            "role": "assistant",
            "content": [
                {"type": "toolCall", "id": "call-real", "name": "sim.query", "arguments": {}}
            ],
            "stopReason": "toolUse",
            "timestamp": 5,
        },
        real_result,
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "the robot is a piper"}],
            "stopReason": "stop",
            "timestamp": 6,
        },
    ]

    normalized = normalize_history_for_model(messages, timestamp=99)
    assert [message["role"] for message in normalized] == [
        "user",
        "assistant",
        "toolResult",
        "user",
        "assistant",
        "toolResult",
        "assistant",
    ]
    synthetic = normalized[2]
    assert synthetic["toolCallId"] == "call-missing"
    assert synthetic["isError"] is True
    assert synthetic["details"]["error"] == "missing_tool_result"
    assert "Do not retry it blindly" in synthetic["content"][0]["text"]
    assert normalized[5] == real_result
