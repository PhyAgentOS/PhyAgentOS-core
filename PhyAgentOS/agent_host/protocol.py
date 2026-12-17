"""Host/Core JSONL protocol for the PAOS agent."""

from __future__ import annotations

import json
from typing import Any

PROTOCOL_VERSION = 1

HOST_MESSAGE_TYPES = {"open", "prompt", "refresh", "tool_result", "abort", "close"}
CORE_MESSAGE_TYPES = {
    "ready",
    "opened",
    "text_delta",
    "message",
    "tool_call",
    "run_settled",
    "history_compacted",
    "error",
}
RUN_STATUSES = {"completed", "failed", "aborted"}


class ProtocolError(ValueError):
    """A Host/Core message does not match the protocol contract."""


def encode_message(message: dict[str, Any]) -> bytes:
    """Encode one protocol message as a UTF-8 JSON line."""
    if not isinstance(message, dict):
        raise TypeError("protocol message must be a dict")
    try:
        return (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
            "utf-8"
        )
    except (TypeError, ValueError) as error:
        raise ProtocolError(f"protocol message is not JSON serializable: {error}") from error


def decode_message(line: bytes | str) -> dict[str, Any]:
    """Decode one JSON line received from the other side of the protocol."""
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
        return message
    if message_type == "opened":
        _required_str(message, "conversation_id")
        return message
    if message_type == "text_delta":
        _required_str(message, "run_id")
        _required_str(message, "delta")
        return message
    if message_type == "message":
        _required_str(message, "run_id")
        validate_history_message(message.get("message"), roles={"assistant"})
        return message
    if message_type == "tool_call":
        _required_str(message, "run_id")
        _required_str(message, "tool_call_id")
        _required_str(message, "name")
        arguments = message.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ProtocolError("tool_call.arguments must be a JSON object")
        return message
    if message_type == "run_settled":
        _required_str(message, "run_id")
        status = message.get("status")
        if status not in RUN_STATUSES:
            raise ProtocolError(f"run_settled.status must be one of {sorted(RUN_STATUSES)}")
        if message.get("error") is not None and not isinstance(message["error"], str):
            raise ProtocolError("run_settled.error must be a string or null")
        return message
    if message_type == "history_compacted":
        _required_str(message, "run_id")
        messages = message.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ProtocolError("history_compacted.messages must be a non-empty list")
        for entry in messages:
            validate_history_message(entry)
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
    history = message.get("history")
    if not isinstance(history, list):
        raise ProtocolError("open.history must be a list")
    for entry in history:
        validate_history_message(entry)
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
    return message


def validate_prompt_message(message: dict[str, Any]) -> dict[str, Any]:
    """Validate a `prompt` message."""
    if message.get("type") != "prompt":
        raise ProtocolError("expected a prompt message")
    _required_str(message, "run_id")
    validate_history_message(message.get("message"), roles={"user"})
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
