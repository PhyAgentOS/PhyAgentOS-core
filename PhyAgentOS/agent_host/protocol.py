"""Host/Core JSONL protocol for the PAOS agent."""

from __future__ import annotations

import json
from typing import Any

PROTOCOL_VERSION = 2

# Maximum UTF-8 byte length of one encoded JSONL protocol line, including its
# trailing newline. This is intentionally far above asyncio's 64 KiB default:
# one line can carry a base64 image tool result or user message (~13.4 MiB for
# a 10 MiB image), a large streamed assistant/thinking or compaction payload,
# or an export-sized diagnostic. Both sides enforce this explicit bound and
# reject over-limit lines instead of truncating them.
MAX_PROTOCOL_LINE_BYTES = 64 * 1024 * 1024

# Bounded read-only session export page limits. The Core enforces these upper
# bounds and defaults; the response envelope plus page payload stays well below
# MAX_PROTOCOL_LINE_BYTES.
DEFAULT_SESSION_EXPORT_MAX_ENTRIES = 20
MAX_SESSION_EXPORT_MAX_ENTRIES = 200
DEFAULT_SESSION_EXPORT_MAX_BYTES = 8 * 1024 * 1024
MAX_SESSION_EXPORT_MAX_BYTES = 32 * 1024 * 1024

HOST_MESSAGE_TYPES = {
    "open",
    "prompt",
    "steer",
    "follow_up",
    "compact",
    "refresh",
    "session_export",
    "tool_result",
    "local_tool_authorization",
    "abort",
    "close",
}
CORE_MESSAGE_TYPES = {
    "ready",
    "opened",
    "text_delta",
    "thinking_delta",
    "assistant_display",
    "tool_call",
    "local_tool_call",
    "local_tool_result",
    "run_settled",
    "session_export_result",
    "retry",
    "compaction",
    "queue_update",
    "input_status",
    "error",
}
RUN_STATUSES = {"completed", "failed", "aborted"}
SESSION_SOURCES = {"existing", "created", "migrated"}
COMPACTION_REASONS = {"manual", "threshold", "overflow"}


class ProtocolError(ValueError):
    """A Host/Core message does not match the protocol contract."""


def encode_message(
    message: dict[str, Any],
    *,
    max_bytes: int = MAX_PROTOCOL_LINE_BYTES,
) -> bytes:
    """Encode one protocol message as a UTF-8 JSON line."""
    if not isinstance(message, dict):
        raise TypeError("protocol message must be a dict")
    try:
        encoded = (
            json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ProtocolError(f"protocol message is not JSON serializable: {error}") from error
    if len(encoded) > max_bytes:
        raise ProtocolError(
            f"protocol line is {len(encoded)} bytes, exceeding the {max_bytes}-byte limit"
        )
    return encoded


def decode_message(
    line: bytes | str,
    *,
    max_bytes: int = MAX_PROTOCOL_LINE_BYTES,
) -> dict[str, Any]:
    """Decode one JSON line received from the other side of the protocol."""
    size = (
        len(line)
        if isinstance(line, bytes)
        else len(line.encode("utf-8")) if isinstance(line, str) else None
    )
    if size is None:
        raise ProtocolError("protocol line must be bytes or str")
    if size > max_bytes:
        raise ProtocolError(
            f"protocol line is {size} bytes, exceeding the {max_bytes}-byte limit"
        )
    try:
        value = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError(f"protocol line is not valid JSON: {error}") from error
    if not isinstance(value, dict):
        raise ProtocolError("protocol message must be a JSON object")
    return value


def validate_core_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate the envelope and type-specific fields of a Core message."""
    message_type = message.get("type")
    if not isinstance(message_type, str) or message_type not in CORE_MESSAGE_TYPES:
        raise ProtocolError(f"unknown Core message type: {message_type!r}")
    if message_type == "ready":
        _protocol_version(message)
        if not isinstance(message.get("steering_receipts", False), bool):
            raise ProtocolError("ready.steering_receipts must be boolean")
        return message
    if message_type == "input_status":
        _required_str(message, "run_id")
        if not _required_str(message, "input_id").strip():
            raise ProtocolError("input_id must not be blank")
        status = _required_str(message, "status")
        if status == "applied":
            validate_history_message(message.get("message"), roles={"user"})
        elif status not in {"handled", "rejected", "invalidated"}:
            raise ProtocolError("unknown input status")
        return message
    if message_type == "opened":
        _required_str(message, "conversation_id")
        _required_str(message, "core_session_id")
        source = message.get("session_source")
        if source not in SESSION_SOURCES:
            raise ProtocolError(
                f"opened.session_source must be one of {sorted(SESSION_SOURCES)}"
            )
        if message.get("migration") is not None:
            _validate_migration_marker(message["migration"], field="opened.migration")
        return message
    if message_type == "text_delta":
        _required_str(message, "run_id")
        _required_str(message, "delta")
        return message
    if message_type == "thinking_delta":
        _required_str(message, "run_id")
        _required_str(message, "delta")
        return message
    if message_type == "retry":
        _required_str(message, "run_id")
        status = message.get("status")
        if status not in {"start", "end"}:
            raise ProtocolError("retry.status must be 'start' or 'end'")
        for field in ("attempt", "maxAttempts", "delayMs"):
            if message.get(field) is not None and not isinstance(message[field], (int, float)):
                raise ProtocolError(f"retry.{field} must be a number")
        if message.get("success") is not None and not isinstance(message["success"], bool):
            raise ProtocolError("retry.success must be a boolean")
        for field in ("errorMessage", "finalError"):
            if message.get(field) is not None and not isinstance(message[field], str):
                raise ProtocolError(f"retry.{field} must be a string")
        return message
    if message_type == "compaction":
        _required_str(message, "run_id")
        status = message.get("status")
        if status not in {"start", "end"}:
            raise ProtocolError("compaction.status must be 'start' or 'end'")
        if message.get("reason") not in COMPACTION_REASONS:
            raise ProtocolError(
                f"compaction.reason must be one of {sorted(COMPACTION_REASONS)}"
            )
        for field in ("aborted", "willRetry"):
            if message.get(field) is not None and not isinstance(message[field], bool):
                raise ProtocolError(f"compaction.{field} must be a boolean")
        if message.get("tokensBefore") is not None and not isinstance(
            message["tokensBefore"], (int, float)
        ):
            raise ProtocolError("compaction.tokensBefore must be a number")
        for field in ("summary", "errorMessage"):
            if message.get(field) is not None and not isinstance(message[field], str):
                raise ProtocolError(f"compaction.{field} must be a string")
        return message
    if message_type == "queue_update":
        _required_str(message, "run_id")
        for field in ("steering", "followUp"):
            values = message.get(field)
            if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
                raise ProtocolError(f"queue_update.{field} must be a list of strings")
        return message
    if message_type == "assistant_display":
        _required_str(message, "run_id")
        if not isinstance(message.get("text"), str):
            raise ProtocolError("assistant_display.text must be a string")
        _required_str(message, "stopReason")
        timestamp = message.get("timestamp")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            raise ProtocolError("assistant_display.timestamp must be a number")
        tool_calls = message.get("toolCalls", [])
        if not isinstance(tool_calls, list):
            raise ProtocolError("assistant_display.toolCalls must be a list")
        for call in tool_calls:
            if not isinstance(call, dict):
                raise ProtocolError("assistant_display.toolCalls entries must be objects")
            _required_str(call, "id")
            _required_str(call, "name")
            if not isinstance(call.get("arguments"), dict):
                raise ProtocolError(
                    "assistant_display.toolCalls arguments must be a JSON object"
                )
        if message.get("usage") is not None and not isinstance(message["usage"], dict):
            raise ProtocolError("assistant_display.usage must be a JSON object")
        if message.get("errorMessage") is not None and not isinstance(
            message["errorMessage"], str
        ):
            raise ProtocolError("assistant_display.errorMessage must be a string")
        return message
    if message_type == "tool_call":
        _required_str(message, "run_id")
        _required_str(message, "tool_call_id")
        _required_str(message, "name")
        arguments = message.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ProtocolError("tool_call.arguments must be a JSON object")
        return message
    if message_type == "local_tool_call":
        _required_str(message, "run_id")
        _required_str(message, "tool_call_id")
        _required_str(message, "name")
        if not isinstance(message.get("arguments"), dict):
            raise ProtocolError("local_tool_call.arguments must be an object")
        if not isinstance(message.get("mutating"), bool):
            raise ProtocolError("local_tool_call.mutating must be a boolean")
        return message
    if message_type == "local_tool_result":
        _required_str(message, "run_id")
        _required_str(message, "tool_call_id")
        _required_str(message, "name")
        if not isinstance(message.get("arguments"), dict):
            raise ProtocolError("local_tool_result.arguments must be an object")
        if not isinstance(message.get("content"), list):
            raise ProtocolError("local_tool_result.content must be a list")
        if not isinstance(message.get("is_error"), bool):
            raise ProtocolError("local_tool_result.is_error must be a boolean")
        if message.get("approved_by") is not None and not isinstance(
            message["approved_by"], str
        ):
            raise ProtocolError("local_tool_result.approved_by must be a string")
        return message
    if message_type == "run_settled":
        _required_str(message, "run_id")
        status = message.get("status")
        if status not in RUN_STATUSES:
            raise ProtocolError(f"run_settled.status must be one of {sorted(RUN_STATUSES)}")
        if message.get("error") is not None and not isinstance(message["error"], str):
            raise ProtocolError("run_settled.error must be a string or null")
        return message
    if message_type == "session_export_result":
        _required_str(message, "request_id")
        _required_str(message, "conversation_id")
        _required_str(message, "core_session_id")
        messages = message.get("messages")
        if not isinstance(messages, list):
            raise ProtocolError("session_export_result.messages must be a list")
        for entry in messages:
            validate_history_message(entry)
        next_cursor = message.get("next_cursor")
        if next_cursor is not None and (
            not isinstance(next_cursor, str) or not next_cursor
        ):
            raise ProtocolError(
                "session_export_result.next_cursor must be a non-empty string or null"
            )
        return message
    _required_str(message, "message")
    return message


def validate_history_message(
    message: object,
    *,
    roles: set[str] | None = None,
) -> dict[str, Any]:
    """Validate one saved or in-flight conversation message."""
    if not isinstance(message, dict):
        raise ProtocolError("history message must be a JSON object")
    role = message.get("role")
    allowed = roles or {"user", "assistant", "toolResult", "compactionSummary"}
    if not isinstance(role, str) or role not in allowed:
        raise ProtocolError(f"history message role must be one of {sorted(allowed)}")
    timestamp = message.get("timestamp")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
        raise ProtocolError("history message timestamp must be a number")
    if role == "compactionSummary":
        _required_str(message, "summary")
        tokens_before = message.get("tokensBefore")
        if isinstance(tokens_before, bool) or not isinstance(tokens_before, (int, float)):
            raise ProtocolError("compactionSummary.tokensBefore must be a number")
        return message
    content = message.get("content")
    if not isinstance(content, list):
        raise ProtocolError("history message content must be a list")

    if role == "user":
        _validate_content_blocks(content)
    elif role == "assistant":
        for block in content:
            if not isinstance(block, dict):
                raise ProtocolError("assistant content block must be a JSON object")
            block_type = block.get("type")
            if block_type == "text":
                _required_str(block, "text")
            elif block_type == "thinking":
                if not isinstance(block.get("thinking"), str):
                    raise ProtocolError("thinking.thinking must be a string")
            elif block_type == "toolCall":
                _required_str(block, "id")
                _required_str(block, "name")
                if not isinstance(block.get("arguments"), dict):
                    raise ProtocolError("toolCall.arguments must be a JSON object")
            else:
                raise ProtocolError(f"unsupported assistant content block: {block_type!r}")
    else:
        _required_str(message, "toolCallId")
        _required_str(message, "toolName")
        if not isinstance(message.get("isError"), bool):
            raise ProtocolError("toolResult.isError must be a boolean")
        _validate_content_blocks(content)
    return message


def validate_open_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate an `open` message; used by the Core at its trust boundary."""
    if message.get("type") != "open":
        raise ProtocolError("expected an open message")
    _protocol_version(message)
    _required_str(message, "conversation_id")
    if not isinstance(message.get("system_prompt"), str):
        raise ProtocolError("open.system_prompt must be a string")
    system_context = message.get("system_context")
    if system_context is not None and not isinstance(system_context, str):
        raise ProtocolError("open.system_context must be a string")
    if "history" in message:
        raise ProtocolError(
            "open.history is no longer supported; use open.migration.history for a one-time migration"
        )
    core_session_id = message.get("core_session_id")
    if core_session_id is not None and (
        not isinstance(core_session_id, str) or not core_session_id
    ):
        raise ProtocolError("open.core_session_id must be a non-empty string")
    migration = message.get("migration")
    if migration is not None:
        if core_session_id is not None:
            raise ProtocolError(
                "open cannot combine core_session_id with migration history"
            )
        _validate_open_migration(migration)
    tools = message.get("tools")
    if not isinstance(tools, list):
        raise ProtocolError("open.tools must be a list")
    for tool in tools:
        if not isinstance(tool, dict):
            raise ProtocolError("tool declaration must be a JSON object")
        _required_str(tool, "name")
        if not isinstance(tool.get("description"), str):
            raise ProtocolError("tool declaration description must be a string")
        if not isinstance(tool.get("parameters"), dict):
            raise ProtocolError("tool declaration parameters must be a JSON object")
    if not isinstance(message.get("model"), dict):
        raise ProtocolError("open.model must be a JSON object")
    for field in ("cwd", "agent_dir"):
        if field in message and (
            not isinstance(message[field], str) or not message[field]
        ):
            raise ProtocolError(f"open.{field} must be a non-empty string")
    if "coding_tools" in message and not isinstance(message["coding_tools"], bool):
        raise ProtocolError("open.coding_tools must be a boolean")
    return message


def validate_prompt_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate a `prompt` message."""
    if message.get("type") != "prompt":
        raise ProtocolError("expected a prompt message")
    _required_str(message, "run_id")
    validate_history_message(message.get("message"), roles={"user"})
    return message


def validate_steer_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate a `steer` or `follow_up` message."""
    if message.get("type") not in {"steer", "follow_up"}:
        raise ProtocolError("expected a steer or follow_up message")
    _required_str(message, "run_id")
    if "input_id" in message:
        if not _required_str(message, "input_id").strip():
            raise ProtocolError("input_id must not be blank")
    validate_history_message(message.get("message"), roles={"user"})
    return message


def validate_local_tool_authorization(message: dict[str, Any]) -> dict[str, Any]:
    """Validate Host authorization of one local coding tool call."""
    if message.get("type") != "local_tool_authorization":
        raise ProtocolError("expected a local_tool_authorization message")
    _required_str(message, "run_id")
    _required_str(message, "tool_call_id")
    if not isinstance(message.get("approved"), bool):
        raise ProtocolError("local_tool_authorization.approved must be a boolean")
    for field in ("approved_by", "reason"):
        if message.get(field) is not None and not isinstance(message[field], str):
            raise ProtocolError(f"local_tool_authorization.{field} must be a string")
    return message


def validate_compact_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate a `compact` message."""
    if message.get("type") != "compact":
        raise ProtocolError("expected a compact message")
    _required_str(message, "run_id")
    instructions = message.get("custom_instructions")
    if instructions is not None and not isinstance(instructions, str):
        raise ProtocolError("compact.custom_instructions must be a string")
    return message


def validate_session_export_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate a read-only paginated `session_export` request."""
    if message.get("type") != "session_export":
        raise ProtocolError("expected a session_export message")
    _required_str(message, "request_id")
    _required_str(message, "conversation_id")
    _required_str(message, "core_session_id")
    cursor = message.get("cursor")
    if cursor is not None and (not isinstance(cursor, str) or not cursor):
        raise ProtocolError("session_export.cursor must be a non-empty string")
    for field in ("max_entries", "max_bytes"):
        value = message.get(field)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            raise ProtocolError(f"session_export.{field} must be a positive integer")
    return message


def validate_refresh_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate a Host `refresh` of the model-facing tool declarations and context."""
    if message.get("type") != "refresh":
        raise ProtocolError("expected a refresh message")
    system_context = message.get("system_context")
    if system_context is not None and not isinstance(system_context, str):
        raise ProtocolError("refresh.system_context must be a string")
    tools = message.get("tools")
    if not isinstance(tools, list):
        raise ProtocolError("refresh.tools must be a list")
    names: set[str] = set()
    for tool in tools:
        if not isinstance(tool, dict):
            raise ProtocolError("tool declaration must be a JSON object")
        name = _required_str(tool, "name")
        if name in names:
            raise ProtocolError(f"duplicate tool declaration: {name!r}")
        names.add(name)
        if not isinstance(tool.get("description"), str):
            raise ProtocolError("tool declaration description must be a string")
        if not isinstance(tool.get("parameters"), dict):
            raise ProtocolError("tool declaration parameters must be a JSON object")
    return message


def user_message(text: str, *, timestamp: int | float) -> dict[str, Any]:
    """Build the canonical user message used in history and on the wire."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("user message text must be a non-empty string")
    return {
        "role": "user",
        "content": [{"type": "text", "text": text}],
        "timestamp": timestamp,
    }


def tool_result_message(
    *,
    tool_call_id: str,
    tool_name: str,
    content: list[dict[str, Any]],
    is_error: bool,
    timestamp: int | float,
    details: Any = None,
) -> dict[str, Any]:
    """Build the canonical tool result message used in history and on the wire."""
    message: dict[str, Any] = {
        "role": "toolResult",
        "toolCallId": tool_call_id,
        "toolName": tool_name,
        "content": content,
        "isError": is_error,
        "timestamp": timestamp,
    }
    if details is not None:
        message["details"] = details
    return message


def text_content(text: str) -> list[dict[str, str]]:
    """Return a one-block model-facing text content list."""
    return [{"type": "text", "text": text}]


def _protocol_version(message: dict[str, Any]) -> None:
    version = message.get("protocol_version")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(
            f"unsupported protocol_version {version!r}; expected {PROTOCOL_VERSION}"
        )


def _validate_open_migration(value: object) -> None:
    if not isinstance(value, dict):
        raise ProtocolError("open.migration must be a JSON object")
    _required_str(value, "source")
    version = value.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ProtocolError("open.migration.version must be a positive integer")
    history = value.get("history")
    if not isinstance(history, list):
        raise ProtocolError("open.migration.history must be a list")
    for entry in history:
        validate_history_message(entry)


def _validate_migration_marker(value: object, *, field: str) -> None:
    if not isinstance(value, dict):
        raise ProtocolError(f"{field} must be a JSON object")
    _required_str(value, "source")
    version = value.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ProtocolError(f"{field}.version must be a positive integer")


def _required_str(message: dict[str, Any], field: str) -> str:
    value = message.get(field)
    if not isinstance(value, str) or not value:
        raise ProtocolError(f"{field} must be a non-empty string")
    return value


def _validate_content_blocks(content: list[Any]) -> None:
    for block in content:
        if not isinstance(block, dict) or block.get("type") not in {"text", "image"}:
            raise ProtocolError("message content supports text and image blocks only")
        if block["type"] == "text":
            _required_str(block, "text")
        else:
            _required_str(block, "data")
            _required_str(block, "mimeType")
