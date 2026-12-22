"""Start and exchange protocol lines with the Node agent Core."""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
from pathlib import Path
from typing import Protocol, runtime_checkable

from PhyAgentOS.agent_host.protocol import (
    MAX_PROTOCOL_LINE_BYTES,
    ProtocolError,
    decode_message,
    encode_message,
)


class WorkerError(RuntimeError):
    """The Node Core worker cannot be started or has left the protocol."""


class WorkerStartError(WorkerError):
    """The Node Core worker executable or built entry point is unavailable."""


@runtime_checkable
class CoreTransport(Protocol):
    """Bidirectional newline-delimited JSON transport to one Core process."""

    async def send(self, message: dict) -> None: ...

    async def receive(self) -> dict | None: ...

    async def close(self) -> None: ...


def default_worker_command() -> list[str]:
    """Resolve the built Core worker command, honoring an explicit override."""
    override = os.environ.get("PHYAGENTOS_AGENT_CORE_COMMAND")
    if override:
        return shlex.split(override)

    node = shutil.which("node")
    if node is None:
        raise WorkerStartError(
            "Node.js was not found on PATH; the PAOS agent Core requires Node.js"
        )
    worker = (
        Path(__file__).resolve().parents[1]
        / "agent_core"
        / "dist"
        / "worker.mjs"
    )
    if not worker.is_file():
        raise WorkerStartError(
            f"agent Core is not built at {worker}; run "
            "'bash scripts/build_agent_core.sh'"
        )
    return [node, str(worker)]


class SubprocessCoreTransport:
    """A long-lived Node child process exchanging one JSON object per line.

    Lines are bounded explicitly in both directions (``MAX_PROTOCOL_LINE_BYTES``
    by default) instead of inheriting asyncio's 64 KiB StreamReader default.
    An over-limit line raises ``WorkerError`` with the byte count and limit;
    it is never truncated or silently split into later protocol events.
    """

    def __init__(
        self,
        process: asyncio.subprocess.Process,
        *,
        max_line_bytes: int = MAX_PROTOCOL_LINE_BYTES,
    ) -> None:
        if max_line_bytes < 1:
            raise ValueError("max_line_bytes must be positive")
        self._process = process
        self._max_line_bytes = max_line_bytes
        self._send_lock = asyncio.Lock()
        self._closed = False

    @property
    def pid(self) -> int | None:
        return self._process.pid

    @property
    def running(self) -> bool:
        return not self._closed and self._process.returncode is None

    @classmethod
    async def start(
        cls,
        command: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        max_line_bytes: int = MAX_PROTOCOL_LINE_BYTES,
    ) -> SubprocessCoreTransport:
        if not command:
            raise WorkerStartError("agent Core command is empty")
        if max_line_bytes < 1:
            raise ValueError("max_line_bytes must be positive")
        environment = dict(os.environ)
        if env is not None:
            environment.update(env)
        try:
            # Keep one byte of headroom so readline() can report an exact
            # over-limit line through our byte check before hitting the reader.
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=None,
                cwd=str(cwd) if cwd is not None else None,
                env=environment,
                limit=max_line_bytes + 1,
            )
        except (FileNotFoundError, PermissionError, OSError) as error:
            raise WorkerStartError(
                f"cannot start agent Core command {command[0]!r}: {error}"
            ) from error
        return cls(process, max_line_bytes=max_line_bytes)

    async def send(self, message: dict) -> None:
        if self._closed or self._process.stdin is None:
            raise WorkerError("agent Core transport is closed")
        try:
            line = encode_message(message, max_bytes=self._max_line_bytes)
        except ProtocolError as error:
            raise WorkerError(
                f"agent Core protocol send rejected: {error}"
            ) from error
        async with self._send_lock:
            try:
                self._process.stdin.write(line)
                await self._process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError) as error:
                raise WorkerError("agent Core closed its input while sending") from error

    async def receive(self) -> dict | None:
        if self._process.stdout is None:
            raise WorkerError("agent Core has no stdout pipe")
        try:
            line = await self._process.stdout.readline()
        except (asyncio.LimitOverrunError, ValueError) as error:
            raise WorkerError(
                "agent Core protocol line exceeds the explicit "
                f"{self._max_line_bytes}-byte limit; refusing to truncate it"
            ) from error
        except (ConnectionResetError, asyncio.IncompleteReadError) as error:
            raise WorkerError("agent Core stdout failed") from error
        if not line:
            return None
        if len(line) > self._max_line_bytes:
            raise WorkerError(
                f"agent Core protocol line is {len(line)} bytes, exceeding the "
                f"explicit {self._max_line_bytes}-byte limit; refusing to truncate it"
            )
        try:
            return decode_message(line, max_bytes=self._max_line_bytes)
        except ProtocolError as error:
            raise WorkerError(f"agent Core wrote an invalid protocol line: {error}") from error

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._process.stdin is not None:
            try:
                self._process.stdin.close()
                await self._process.stdin.wait_closed()
            except (BrokenPipeError, ConnectionResetError):
                pass
        if self._process.returncode is None:
            try:
                self._process.terminate()
                await asyncio.wait_for(self._process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                # Node may have exited while the event loop drained its pipes.
                try:
                    self._process.kill()
                except ProcessLookupError:
                    return
                await self._process.wait()
            except ProcessLookupError:
                pass


__all__ = [
    "CoreTransport",
    "SubprocessCoreTransport",
    "WorkerError",
    "WorkerStartError",
    "default_worker_command",
]
