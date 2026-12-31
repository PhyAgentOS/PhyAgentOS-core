"""Spawn tool for creating background subagents."""

from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from PhyAgentOS.agent.tools.base import Tool

if TYPE_CHECKING:
    from PhyAgentOS.agent.subagent import SubagentManager


class SpawnTool(Tool):
    """Tool to spawn a subagent for background task execution."""

    def __init__(self, manager: "SubagentManager"):
        self._manager = manager
        # Direct turns can overlap while the shared tool is waiting for a model response.
        self._context: ContextVar[tuple[str, str, str, dict[str, Any] | None]] = ContextVar(
            "spawn_context", default=("cli", "direct", "cli:direct", None)
        )

    def set_context(
        self,
        channel: str,
        chat_id: str,
        session_key: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Set the origin context for subagent announcements."""
        self._context.set((channel, chat_id, session_key or f"{channel}:{chat_id}", metadata))

    @property
    def name(self) -> str:
        return "spawn"

    @property
    def description(self) -> str:
        return (
            "Spawn a subagent to handle a task in the background. "
            "Use this for complex or time-consuming tasks that can run independently. "
            "The subagent will complete the task and report back when done."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "The task for the subagent to complete",
                },
                "label": {
                    "type": "string",
                    "description": "Optional short label for the task (for display)",
                },
            },
            "required": ["task"],
        }

    async def execute(self, task: str, label: str | None = None, **kwargs: Any) -> str:
        """Spawn a subagent to execute the given task."""
        channel, chat_id, session_key, metadata = self._context.get()
        return await self._manager.spawn(
            task=task,
            label=label,
            origin_channel=channel,
            origin_chat_id=chat_id,
            session_key=session_key,
            origin_metadata=metadata,
        )
