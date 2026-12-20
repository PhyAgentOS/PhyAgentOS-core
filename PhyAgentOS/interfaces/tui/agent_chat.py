"""Interactive terminal chat for the PAOS agent."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from rich.console import Console

if TYPE_CHECKING:
    from PhyAgentOS.agent_host import AgentHost


class AgentChatTUI:
    """Present one PAOS conversation as a terminal chat."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def show_session(self, host: AgentHost) -> None:
        """Show the conversation identity and the tools visible to it."""
        self.console.print(f"[dim]Conversation: {host.conversation_id}[/dim]")
        if host.tools:
            self.console.print(
                "[dim]Tools: "
                + ", ".join(tool.tool_id for tool in host.tools)
                + "[/dim]"
            )

    async def run(self, host: AgentHost, message: str | None) -> int:
        """Run one message or an interactive loop; return a process exit code."""
        self.show_session(host)
        if message is not None:
            return 0 if await self._submit(host, message) else 1
        self.console.print(
            "[dim]Commands: /compact [instructions], /exit.[/dim]"
        )
        while True:
            try:
                text = await asyncio.to_thread(input, "you> ")
            except (EOFError, KeyboardInterrupt):
                self.console.print()
                break
            stripped = text.strip()
            if not stripped:
                continue
            if stripped in {"/exit", "/quit", "exit", "quit"}:
                break
            if stripped == "/compact" or stripped.startswith("/compact "):
                instructions = stripped[len("/compact") :].strip() or None
                result = await host.compact(instructions)
                if result.ok:
                    self.console.print("[dim]Compacted conversation history.[/dim]")
                else:
                    self.console.print(
                        f"[red]Compaction failed: {result.error}[/red]"
                    )
                continue
            await self._submit(host, text)
        return 0

    async def _submit(self, host: AgentHost, text: str) -> bool:
        result = await host.submit(text, on_text=self._stream_text)
        self.console.print()
        if not result.ok:
            self.console.print(f"[red]Run failed: {result.error}[/red]")
            return False
        return True

    def _stream_text(self, delta: str) -> None:
        self.console.print(delta, end="", markup=False, highlight=False)


__all__ = ["AgentChatTUI"]
