"""Interactive terminal chat for the PAOS agent."""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

from rich.console import Console

if TYPE_CHECKING:
    from PhyAgentOS.agent_host import AgentHost


class AgentChatTUI:
    """Present one PAOS conversation as a terminal chat."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()
        self._approval: asyncio.Future[bool] | None = None

    async def confirm(self, prompt: str) -> bool:
        """Use the chat's sole input reader for approval during an active turn."""
        if self._approval is not None:
            return False
        self._approval = asyncio.get_running_loop().create_future()
        try:
            self.console.print(prompt + " [y/N] ", end="", markup=False)
            return await self._approval
        finally:
            self._approval = None

    async def _read_line(self) -> str:
        # A blocked executor input() would hold asyncio.run open on Ctrl+C.
        loop = asyncio.get_running_loop()
        if sys.stdin.isatty() and sys.platform != "win32":
            ready = loop.create_future()
            fd = sys.stdin.fileno()

            def readable() -> None:
                if not ready.done():
                    ready.set_result(None)

            loop.add_reader(fd, readable)
            try:
                await ready
            finally:
                loop.remove_reader(fd)
            line = sys.stdin.readline()
            if not line:
                raise EOFError
            return line.rstrip("\n")
        return await asyncio.to_thread(input, "")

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
            "While busy, type an update. At approval, use /steer <update>. "
            "Commands: /compact [instructions], /cancel, /pause (leave task running), /exit.",
            style="dim", markup=False,
        )
        turn: asyncio.Task[bool] | None = None
        reader: asyncio.Task[str] | None = None
        try:
            while True:
                if turn is None:
                    self.console.print("you> ", end="")
                if reader is None:
                    reader = asyncio.create_task(self._read_line())
                late_input = False
                if turn is not None:
                    await asyncio.wait((reader, turn), return_when=asyncio.FIRST_COMPLETED)
                    if turn.done():
                        await turn
                        turn = None
                        if not reader.done():
                            continue
                        late_input = True
                try:
                    text = await reader
                except (EOFError, KeyboardInterrupt):
                    text = "/exit"
                reader = None
                stripped = text.strip()
                if stripped == "/pause":
                    await host.pause()
                    self.console.print("Task retained. Resume with paos agent -c " + host.conversation_id)
                    break
                if stripped == "/cancel":
                    if turn is not None:
                        await host.abort()
                        await self._finish_interrupted(turn)
                        turn = None
                        warning = host.cleanup_warning
                    else:
                        warning = await host.cancel_owned_task()
                    self.console.print(warning or "No pending task in this conversation.", markup=False)
                    continue
                if stripped in {"/exit", "/quit", "exit", "quit"}:
                    if turn is not None:
                        if sys.stdin.isatty() or self._approval is not None:
                            await host.abort()
                        else:
                            # Preserve the final turn of piped input.
                            await turn
                    break
                parts = stripped.split(maxsplit=1) if stripped.startswith("/") else []
                explicit_steer = bool(parts) and parts[0] == "/steer"
                approval = self._approval
                if approval is not None and not approval.done() and not explicit_steer:
                    approval.set_result(stripped.lower() in {"y", "yes"})
                    continue
                if not stripped:
                    continue
                if late_input:
                    # The line was read during the old turn. Never submit it as a new goal.
                    self.console.print("Steering unconfirmed. Turn ended before delivery.")
                    continue
                if explicit_steer:
                    if turn is None or len(parts) < 2:
                        self.console.print("Use /steer <update> during an active turn.")
                        continue
                    stripped = parts[1]
                elif turn is not None and parts:
                    self.console.print("Turn in progress. Use /steer, /cancel or /pause.")
                    continue
                if turn is not None:
                    # Invalidate pending proposals before releasing the waiting approval.
                    await host.steer(stripped, on_status=self._input_status)
                    if approval is not None and not approval.done():
                        approval.set_result(False)
                    continue
                if stripped == "/compact" or stripped.startswith("/compact "):
                    instructions = stripped[len("/compact") :].strip() or None
                    result = await host.compact(instructions)
                    if result.ok:
                        self.console.print("[dim]Compacted conversation history.[/dim]")
                    else:
                        self.console.print(f"[red]Compaction failed: {result.error}[/red]")
                    continue
                turn = asyncio.create_task(self._submit(host, text))
        except asyncio.CancelledError:
            if turn is not None:
                turn.cancel()
                await asyncio.gather(turn, return_exceptions=True)
                turn = None
            raise
        finally:
            if reader is not None:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            if turn is not None:
                await self._finish_interrupted(turn)
        return 0

    @staticmethod
    async def _finish_interrupted(turn: asyncio.Task[bool]) -> None:
        # Give the Core a chance to settle normally, then drop a stuck reader.
        if not turn.done():
            await asyncio.wait((turn,), timeout=1)
        if not turn.done():
            turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)

    async def _submit(self, host: AgentHost, text: str) -> bool:
        result = await host.submit(text, on_text=self._stream_text)
        self.console.print()
        if not result.ok and result.status != "aborted":
            self.console.print(f"[red]Run failed: {result.error}[/red]")
            return False
        return result.ok

    def _input_status(self, _input_id: str, status: str) -> None:
        message = {
            "invalidated": "invalidated. New starts blocked this turn",
            "handled": "handled by an extension",
            "unsupported": "unsupported. Rebuild the agent Core",
        }.get(status, status)
        self.console.print(f"Steering {message}.", markup=False)

    def _stream_text(self, delta: str) -> None:
        self.console.print(delta, end="", markup=False, highlight=False)


__all__ = ["AgentChatTUI"]
