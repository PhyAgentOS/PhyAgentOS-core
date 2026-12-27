"""Build Core open messages without seeding history behind an explicit binding."""

from __future__ import annotations

from typing import Any, Sequence

from PhyAgentOS.agent_host.config import ModelConfig
from PhyAgentOS.agent_host.protocol import PROTOCOL_VERSION


def build_open_message(
    *,
    conversation_id: str,
    system_prompt: str,
    tools: Sequence[Any],
    model: ModelConfig,
    core_session_id: str | None = None,
    migration: dict[str, Any] | None = None,
    system_context: str = "",
    cwd: str | None = None,
    agent_dir: str | None = None,
    coding_tools: bool = False,
) -> dict[str, Any]:
    """Build the ``open`` message for one explicit Core session lifecycle.

    A bound conversation names its existing Core session and never sends Host
    display history. An unbound legacy conversation may carry a one-time
    migration payload; an unbound new conversation carries neither field and
    lets the Core attach to or create its own session.
    """
    if core_session_id is not None and migration is not None:
        raise ValueError("open message cannot combine core_session_id with migration")
    declarations = [
        dict(tool.declaration()) if hasattr(tool, "declaration") else dict(tool)
        for tool in tools
    ]
    payload: dict[str, Any] = {
        "type": "open",
        "protocol_version": PROTOCOL_VERSION,
        "conversation_id": conversation_id,
        "system_prompt": system_prompt,
        "system_context": system_context,
        "tools": declarations,
        "model": model.to_wire(),
    }
    if core_session_id is not None:
        payload["core_session_id"] = core_session_id
    if migration is not None:
        payload["migration"] = migration
    if cwd:
        payload["cwd"] = cwd
    if agent_dir:
        payload["agent_dir"] = agent_dir
    if coding_tools:
        payload["coding_tools"] = True
    return payload


__all__ = ["build_open_message"]
