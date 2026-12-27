from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host.history import (
    Conversation,
    ConversationStore,
    CoreSessionBinding,
    HistoryError,
    normalize_history_for_model,
)
from PhyAgentOS.agent_host.protocol import (
    MAX_PROTOCOL_LINE_BYTES,
    PROTOCOL_VERSION,
    ProtocolError,
    decode_message,
    encode_message,
    tool_result_message,
    user_message,
    validate_compact_message,
    validate_core_message,
    validate_history_message,
    validate_open_message,
    validate_session_export_message,
    validate_steer_message,
)


def test_protocol_roundtrip_and_validation() -> None:
    message = {
        "type": "open",
        "protocol_version": PROTOCOL_VERSION,
        "conversation_id": "conv-1",
        "core_session_id": "core-session-1",
        "system_prompt": "system",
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


def test_assistant_display_message_validation() -> None:
    message = {
        "type": "assistant_display",
        "run_id": "r",
        "text": "visible reply",
        "stopReason": "stop",
        "timestamp": 10,
        "toolCalls": [
            {"id": "call-1", "name": "forge_query_sim", "arguments": {}}
        ],
        "usage": {"input": 1, "output": 2},
    }
    assert validate_core_message(message) == message
    with pytest.raises(ProtocolError, match="assistant_display.text"):
        validate_core_message({**message, "text": 3})
    with pytest.raises(ProtocolError, match="toolCalls"):
        validate_core_message(
            {**message, "toolCalls": [{"id": "call-1", "name": "x"}]}
        )
    with pytest.raises(ProtocolError, match="unknown Core message type"):
        validate_core_message(
            {
                "type": "history_compacted",
                "run_id": "r",
                "messages": [user_message("summary", timestamp=1)],
            }
        )


def test_session_export_request_and_result_validation() -> None:
    request = {
        "type": "session_export",
        "request_id": "export-1",
        "conversation_id": "conv-1",
        "core_session_id": "core_session_1",
        "cursor": "0",
        "max_entries": 5,
        "max_bytes": 1024,
    }
    assert validate_session_export_message(request) == request
    for field, value in (
        ("cursor", ""),
        ("max_entries", 0),
        ("max_bytes", -1),
        ("max_entries", True),
    ):
        with pytest.raises(ProtocolError, match=field):
            validate_session_export_message({**request, field: value})

    result = {
        "type": "session_export_result",
        "request_id": "export-1",
        "conversation_id": "conv-1",
        "core_session_id": "core_session_1",
        "messages": [
            user_message("question", timestamp=1),
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "full reasoning"},
                    {"type": "text", "text": "answer"},
                ],
                "stopReason": "stop",
                "timestamp": 2,
                "usage": {"input": 1, "output": 2},
            },
        ],
        "next_cursor": "2",
    }
    assert validate_core_message(result) == result
    with pytest.raises(ProtocolError, match="next_cursor"):
        validate_core_message({**result, "next_cursor": ""})
    with pytest.raises(ProtocolError, match="messages"):
        validate_core_message({**result, "messages": "not-a-list"})
    with pytest.raises(ProtocolError, match="request_id"):
        validate_core_message({**result, "request_id": ""})
    with pytest.raises(ProtocolError, match="thinking"):
        validate_core_message(
            {
                **result,
                "messages": [
                    {
                        "role": "assistant",
                        "content": [{"type": "thinking", "thinking": 3}],
                        "stopReason": "stop",
                        "timestamp": 2,
                    }
                ],
            }
        )


def test_opened_message_requires_core_session_identity() -> None:
    opened = {
        "type": "opened",
        "conversation_id": "conv-1",
        "core_session_id": "core_session_1",
        "session_source": "created",
    }
    assert validate_core_message(opened) == opened
    with pytest.raises(ProtocolError, match="core_session_id"):
        validate_core_message({**opened, "core_session_id": ""})
    with pytest.raises(ProtocolError, match="session_source"):
        validate_core_message({**opened, "session_source": "unknown"})
    migrated = {
        **opened,
        "session_source": "migrated",
        "migration": {"source": "host_conversation_v1", "version": 1},
    }
    assert validate_core_message(migrated) == migrated


def test_protocol_line_byte_bound_is_explicit_and_rejects_over_limit() -> None:
    assert MAX_PROTOCOL_LINE_BYTES >= 16 * 1024 * 1024
    large = {
        "type": "assistant_display",
        "run_id": "run-large",
        "text": "A" * (70 * 1024),
        "stopReason": "stop",
        "timestamp": 1,
    }
    line = encode_message(large)
    assert len(line) > 64 * 1024
    assert decode_message(line) == large
    with pytest.raises(ProtocolError, match="exceeding the 64-byte limit"):
        encode_message(large, max_bytes=64)
    with pytest.raises(ProtocolError, match="exceeding the 64-byte limit"):
        decode_message(line, max_bytes=64)


@pytest.mark.asyncio
async def test_subprocess_transport_fails_clearly_on_over_limit_lines() -> None:
    import sys

    from PhyAgentOS.agent_host.worker import SubprocessCoreTransport, WorkerError

    script = (
        "import sys\n"
        "line = '{\"type\":\"text_delta\",\"run_id\":\"r\",\"delta\":\"'\n"
        "line += 'x' * 300 + '\"}\\n'\n"
        "sys.stdout.write(line)\n"
        "sys.stdout.flush()\n"
        "sys.stdin.readline()\n"
    )
    transport = await SubprocessCoreTransport.start(
        [sys.executable, "-c", script],
        max_line_bytes=128,
    )
    try:
        with pytest.raises(WorkerError, match="exceeds the explicit 128-byte limit"):
            await transport.receive()
        with pytest.raises(WorkerError, match="exceeding the 128-byte limit"):
            await transport.send(
                {
                    "type": "assistant_display",
                    "run_id": "r",
                    "text": "x" * 300,
                    "stopReason": "stop",
                    "timestamp": 1,
                }
            )
    finally:
        await transport.close()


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


def test_validates_thinking_blocks_and_new_core_events() -> None:
    assistant = {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "considering"},
            {"type": "text", "text": "answer"},
        ],
        "stopReason": "stop",
        "timestamp": 1,
    }
    assert validate_history_message(assistant) == assistant
    with pytest.raises(ProtocolError, match="thinking"):
        validate_history_message(
            {**assistant, "content": [{"type": "thinking", "thinking": 3}]}
        )

    assert validate_core_message(
        {"type": "thinking_delta", "run_id": "r", "delta": "hmm"}
    )["delta"] == "hmm"
    assert validate_core_message(
        {
            "type": "retry",
            "run_id": "r",
            "status": "start",
            "attempt": 1,
            "maxAttempts": 3,
            "delayMs": 1000,
            "errorMessage": "overloaded",
        }
    )["status"] == "start"
    with pytest.raises(ProtocolError, match="retry.status"):
        validate_core_message({"type": "retry", "run_id": "r", "status": "wait"})
    assert validate_core_message(
        {
            "type": "compaction",
            "run_id": "r",
            "status": "end",
            "reason": "threshold",
            "aborted": False,
            "willRetry": False,
            "tokensBefore": 506,
            "summary": "summary",
        }
    )["reason"] == "threshold"
    with pytest.raises(ProtocolError, match="compaction.reason"):
        validate_core_message(
            {"type": "compaction", "run_id": "r", "status": "end", "reason": "other"}
        )
    assert validate_core_message(
        {"type": "queue_update", "run_id": "r", "steering": ["a"], "followUp": []}
    )["steering"] == ["a"]
    with pytest.raises(ProtocolError, match="queue_update.steering"):
        validate_core_message(
            {"type": "queue_update", "run_id": "r", "steering": "a", "followUp": []}
        )


def test_validates_new_host_commands_and_open_fields() -> None:
    message = user_message("go", timestamp=1)
    assert (
        validate_steer_message({"type": "steer", "run_id": "r", "message": message})[
            "type"
        ]
        == "steer"
    )
    assert (
        validate_steer_message(
            {"type": "follow_up", "run_id": "r", "message": message}
        )["type"]
        == "follow_up"
    )
    assert (
        validate_compact_message(
            {"type": "compact", "run_id": "r", "custom_instructions": "focus"}
        )["custom_instructions"]
        == "focus"
    )
    with pytest.raises(ProtocolError, match="custom_instructions"):
        validate_compact_message(
            {"type": "compact", "run_id": "r", "custom_instructions": 3}
        )

    opened = {
        "type": "open",
        "protocol_version": PROTOCOL_VERSION,
        "conversation_id": "conv-1",
        "system_prompt": "system",
        "tools": [],
        "model": {"provider": "fake", "model": "fake"},
        "cwd": "/tmp/paos-workspace",
        "agent_dir": "/tmp/paos-agent",
        "coding_tools": True,
    }
    assert validate_open_message(opened)["coding_tools"] is True
    with pytest.raises(ProtocolError, match="open.cwd"):
        validate_open_message({**opened, "cwd": ""})
    with pytest.raises(ProtocolError, match="open.coding_tools"):
        validate_open_message({**opened, "coding_tools": "yes"})

    migrated = {
        **opened,
        "migration": {
            "source": "host_conversation_v1",
            "version": 1,
            "history": [user_message("earlier", timestamp=1)],
        },
    }
    assert validate_open_message(migrated)["migration"]["history"][0]["role"] == "user"
    with pytest.raises(ProtocolError, match="open.history is no longer supported"):
        validate_open_message({**opened, "history": []})
    with pytest.raises(ProtocolError, match="combine core_session_id with migration"):
        validate_open_message({**migrated, "core_session_id": "core_1"})
    with pytest.raises(ProtocolError, match="migration.version"):
        validate_open_message(
            {**migrated, "migration": {"source": "host_conversation_v1", "version": 0, "history": []}}
        )
    with pytest.raises(ProtocolError, match="unsupported protocol_version"):
        validate_open_message({**opened, "protocol_version": PROTOCOL_VERSION + 1})


def test_conversation_binding_round_trip_and_migration_marker_validation(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = store.create("bound-conv")
    conversation.core_binding = CoreSessionBinding(
        core_session_id="core_session_1",
        migration={
            "source": "host_conversation_v1",
            "version": 1,
            "lossless": False,
            "migrated_at": 10.0,
        },
    )
    store.save(conversation)
    restored = store.load("bound-conv")
    assert restored.core_session_id == "core_session_1"
    assert restored.core_binding is not None
    assert restored.core_binding.migration is not None
    assert restored.core_binding.migration["lossless"] is False
    raw = json.loads((tmp_path / "bound-conv.json").read_text(encoding="utf-8"))
    assert raw["core_binding"]["core_session_id"] == "core_session_1"

    corrupt = {**raw, "core_binding": {**raw["core_binding"], "version": 9}}
    (tmp_path / "corrupt-binding.json").write_text(json.dumps(corrupt), encoding="utf-8")
    with pytest.raises(HistoryError, match="core_binding.version"):
        store.load("corrupt-binding")
    lossy = {
        **raw,
        "core_binding": {
            **raw["core_binding"],
            "migration": {
                "source": "host_conversation_v1",
                "version": 1,
                "lossless": True,
            },
        },
    }
    (tmp_path / "lossless-binding.json").write_text(json.dumps(lossy), encoding="utf-8")
    with pytest.raises(HistoryError, match="lossless"):
        store.load("lossless-binding")
