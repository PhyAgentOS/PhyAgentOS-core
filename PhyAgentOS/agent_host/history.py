"""Persistent conversation history owned by the Python agent host."""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PhyAgentOS.agent_host.protocol import (
    ProtocolError,
    tool_result_message,
    validate_history_message,
)
from PhyAgentOS.config.paths import get_agent_conversation_dir

CONVERSATION_VERSION = 1
CORE_BINDING_VERSION = 1
MIGRATION_SOURCE_HOST_CONVERSATION = "host_conversation_v1"
MIGRATION_VERSION = 1
_SAFE_ID_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
_SAFE_CORE_SESSION_ID_CHARS = _SAFE_ID_CHARS | {"."}


class HistoryError(ValueError):
    """Persisted conversation history is malformed or unsafe to load."""


class ConversationNotFoundError(HistoryError):
    """The requested conversation does not exist."""


def _validate_conversation_id(conversation_id: str) -> str:
    if (
        not isinstance(conversation_id, str)
        or not conversation_id
        or conversation_id in {".", ".."}
        or any(character not in _SAFE_ID_CHARS for character in conversation_id)
    ):
        raise HistoryError(
            "conversation_id must contain only letters, digits, '-' and '_'"
        )
    return conversation_id


@dataclass(frozen=True)
class CoreSessionBinding:
    """Explicit Host conversation -> Core session binding and migration provenance."""

    core_session_id: str
    version: int = CORE_BINDING_VERSION
    migration: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": self.version,
            "core_session_id": self.core_session_id,
        }
        if self.migration is not None:
            payload["migration"] = self.migration
        return payload

    @classmethod
    def from_dict(cls, value: object) -> CoreSessionBinding:
        if not isinstance(value, dict):
            raise HistoryError("core_binding must be a JSON object")
        if value.get("version") != CORE_BINDING_VERSION:
            raise HistoryError(
                f"core_binding.version must be {CORE_BINDING_VERSION}, "
                f"got {value.get('version')!r}"
            )
        session_id = value.get("core_session_id")
        if (
            not isinstance(session_id, str)
            or not session_id
            or any(character not in _SAFE_CORE_SESSION_ID_CHARS for character in session_id)
        ):
            raise HistoryError("core_binding.core_session_id is not a valid session id")
        migration = value.get("migration")
        if migration is not None:
            if not isinstance(migration, dict):
                raise HistoryError("core_binding.migration must be a JSON object")
            source = migration.get("source")
            version = migration.get("version")
            if not isinstance(source, str) or not source:
                raise HistoryError("core_binding.migration.source must be a non-empty string")
            if isinstance(version, bool) or not isinstance(version, int) or version < 1:
                raise HistoryError(
                    "core_binding.migration.version must be a positive integer"
                )
            if "lossless" in migration and migration["lossless"] is not False:
                raise HistoryError(
                    "core_binding.migration.lossless must be false; host migration is lossy"
                )
        return cls(
            core_session_id=session_id,
            version=CORE_BINDING_VERSION,
            migration=migration,
        )


@dataclass
class Conversation:
    """One PAOS conversation, its user-visible messages, and Core session binding."""

    conversation_id: str
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    messages: list[dict[str, Any]] = field(default_factory=list)
    core_binding: CoreSessionBinding | None = None

    @property
    def core_session_id(self) -> str | None:
        return self.core_binding.core_session_id if self.core_binding else None

    def append(self, message: dict[str, Any]) -> None:
        validate_history_message(message)
        self.messages.append(message)
        self.updated_at = time.time()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": CONVERSATION_VERSION,
            "conversation_id": self.conversation_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "messages": self.messages,
        }
        if self.core_binding is not None:
            payload["core_binding"] = self.core_binding.to_dict()
        return payload

    @classmethod
    def from_dict(cls, value: object) -> Conversation:
        if not isinstance(value, dict):
            raise HistoryError("conversation record must be a JSON object")
        if value.get("version") != CONVERSATION_VERSION:
            raise HistoryError(
                f"conversation version must be {CONVERSATION_VERSION}, "
                f"got {value.get('version')!r}"
            )
        conversation_id = _validate_conversation_id(value.get("conversation_id"))
        messages = value.get("messages")
        if not isinstance(messages, list):
            raise HistoryError("conversation messages must be a list")
        for message in messages:
            try:
                validate_history_message(message)
            except ProtocolError as error:
                raise HistoryError(f"invalid conversation message: {error}") from error
        core_binding = value.get("core_binding")
        if core_binding is not None:
            core_binding = CoreSessionBinding.from_dict(core_binding)
        created_at = value.get("created_at", time.time())
        updated_at = value.get("updated_at", created_at)
        for label, timestamp in (("created_at", created_at), ("updated_at", updated_at)):
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                raise HistoryError(f"conversation {label} must be a number")
        return cls(
            conversation_id=conversation_id,
            created_at=float(created_at),
            updated_at=float(updated_at),
            messages=messages,
            core_binding=core_binding,
        )


class ConversationStore:
    """Load and atomically save conversations under one directory."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or get_agent_conversation_dir()).expanduser()

    def _path(self, conversation_id: str) -> Path:
        safe_id = _validate_conversation_id(conversation_id)
        return self.root / f"{safe_id}.json"

    def create(self, conversation_id: str | None = None) -> Conversation:
        identifier = _validate_conversation_id(conversation_id or uuid.uuid4().hex)
        path = self._path(identifier)
        if path.exists():
            raise HistoryError(f"conversation {identifier!r} already exists")
        conversation = Conversation(conversation_id=identifier)
        self.save(conversation)
        return conversation

    def load_or_create(self, conversation_id: str | None = None) -> Conversation:
        if conversation_id is None:
            return self.create()
        try:
            return self.load(conversation_id)
        except ConversationNotFoundError:
            return self.create(conversation_id)

    def load(self, conversation_id: str) -> Conversation:
        path = self._path(conversation_id)
        try:
            with open(path, encoding="utf-8") as handle:
                value = json.load(handle)
        except FileNotFoundError as error:
            raise ConversationNotFoundError(
                f"conversation {conversation_id!r} was not found"
            ) from error
        except (OSError, json.JSONDecodeError) as error:
            raise HistoryError(f"cannot read conversation {path}: {error}") from error
        return Conversation.from_dict(value)

    def save(self, conversation: Conversation) -> None:
        path = self._path(conversation.conversation_id)
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            conversation.to_dict(), ensure_ascii=False, sort_keys=True, indent=2
        )
        temporary, temporary_path = _write_private_temp(self.root, conversation.conversation_id)
        try:
            with os.fdopen(temporary, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, path)
        except BaseException:
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass
            raise

    def list_ids(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(
            path.stem
            for path in self.root.glob("*.json")
            if path.is_file() and path.stem
        )


def _write_private_temp(root: Path, conversation_id: str) -> tuple[int, Path]:
    import tempfile

    descriptor, name = tempfile.mkstemp(
        prefix=f".{conversation_id}.",
        suffix=".tmp",
        dir=root,
    )
    return descriptor, Path(name)


def normalize_history_for_model(
    messages: list[dict[str, Any]],
    *,
    timestamp: float | None = None,
) -> list[dict[str, Any]]:
    """Return a best-effort one-time migration projection for legacy Host history.

    This is only used when an unbound legacy conversation is migrated into a new
    Core session; it is never used to seed or rebuild a bound Core session. A
    crash can leave an assistant tool-call message without its result. The raw
    Host display log keeps that fact; this projection inserts an explicit
    unknown result so the migrated Core session can continue safely, without
    inventing or replaying a call. Real tool results are preserved in place.
    """
    now = time.time() if timestamp is None else timestamp
    normalized: list[dict[str, Any]] = []
    pending: list[tuple[str, str]] = []

    def flush_missing() -> None:
        for tool_call_id, tool_name in pending:
            normalized.append(_missing_tool_result(tool_call_id, tool_name, now))
        pending.clear()

    for message in messages:
        role = message.get("role")
        if role == "toolResult":
            tool_call_id = message.get("toolCallId")
            matches = next(
                (
                    index
                    for index, (pending_id, _) in enumerate(pending)
                    if pending_id == tool_call_id
                ),
                None,
            )
            if matches is None:
                # An orphan result has no assistant call to answer; drop it from
                # the model projection instead of corrupting the transcript.
                continue
            for tool_call_id, tool_name in pending[:matches]:
                normalized.append(_missing_tool_result(tool_call_id, tool_name, now))
            normalized.append(message)
            pending = pending[matches + 1 :]
            continue

        if pending:
            flush_missing()

        normalized.append(message)
        if role == "assistant":
            for block in message.get("content", []):
                if isinstance(block, dict) and block.get("type") == "toolCall":
                    tool_call_id = block.get("id")
                    tool_name = block.get("name")
                    if isinstance(tool_call_id, str) and isinstance(tool_name, str):
                        pending.append((tool_call_id, tool_name))

    if pending:
        flush_missing()
    return normalized


def _missing_tool_result(
    tool_call_id: str,
    tool_name: str,
    timestamp: float,
) -> dict[str, Any]:
    return tool_result_message(
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        content=[
            {
                "type": "text",
                "text": (
                    "This tool call did not produce a recorded result before "
                    "conversation recovery; execution state is unknown. "
                    "Do not retry it blindly."
                ),
            }
        ],
        is_error=True,
        details={"error": "missing_tool_result", "recovered": True},
        timestamp=timestamp,
    )


__all__ = [
    "CONVERSATION_VERSION",
    "CORE_BINDING_VERSION",
    "MIGRATION_SOURCE_HOST_CONVERSATION",
    "MIGRATION_VERSION",
    "Conversation",
    "ConversationNotFoundError",
    "ConversationStore",
    "CoreSessionBinding",
    "HistoryError",
    "normalize_history_for_model",
]
