"""Bridge the Skill runtime's model tools into the PAOS Host tool boundary."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

from PhyAgentOS.forge.agent_tools import ForgeToolResult


class SkillToolsetError(RuntimeError):
    """The Skill runtime tool provider cannot be inspected or used."""


def load_skill_agent_tools(*, factory: Any | None = None, **kwargs: Any) -> Any:
    """Return the Skill runtime tool provider for this PAOS build.

    Keyword arguments are forwarded to ``SkillAgentTools``. Import and
    construction errors are not swallowed: the CLI must surface a missing or
    broken Skill tool layer instead of silently running without it.
    """
    if factory is not None:
        return factory()
    from PhyAgentOS.skill_runtime.agent_tools import SkillAgentTools

    return SkillAgentTools(**kwargs)


class SkillToolset:
    """Cache and execute the stable Skill-management declarations.

    The provider contract is owned by the Skill runtime layer: ``declarations()``
    returns model tool declarations and ``execute(name, arguments, *, caller_id)``
    returns a :class:`ForgeToolResult`. Host policy, not the model, decides what
    may run.
    """

    def __init__(self, provider: Any) -> None:
        self.provider = provider
        self._declarations: dict[str, dict[str, Any]] = {}
        self.error: str | None = None

    @property
    def declarations(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(declaration) for declaration in self._declarations.values())

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._declarations)

    def has(self, name: str) -> bool:
        return name in self._declarations

    def allowed_arguments(self, name: str) -> set[str]:
        declaration = self._declarations.get(name)
        if declaration is None:
            return set()
        parameters = declaration.get("parameters")
        if not isinstance(parameters, dict):
            return set()
        properties = parameters.get("properties")
        if not isinstance(properties, dict):
            return set()
        return {key for key in properties if isinstance(key, str)}

    def refresh(self) -> tuple[dict[str, Any], ...]:
        """Replace cached declarations from the provider, keeping the old set on error."""
        try:
            raw = self.provider.declarations()
        except Exception as error:
            self.error = f"{type(error).__name__}: {error}"
            return self.declarations
        if not isinstance(raw, (list, tuple)):
            self.error = "Skill tool declarations must be a list"
            return self.declarations
        declarations: dict[str, dict[str, Any]] = {}
        for entry in raw:
            if not isinstance(entry, dict):
                self.error = "each Skill tool declaration must be an object"
                return self.declarations
            name = entry.get("name")
            description = entry.get("description")
            parameters = entry.get("parameters")
            if not isinstance(name, str) or not name:
                self.error = "each Skill tool declaration needs a non-empty name"
                return self.declarations
            if name in declarations:
                self.error = f"duplicate Skill tool declaration: {name!r}"
                return self.declarations
            if not isinstance(description, str):
                description = ""
            if not isinstance(parameters, dict):
                self.error = f"Skill tool {name!r} parameters must be an object"
                return self.declarations
            declarations[name] = {
                "name": name,
                "description": description,
                "parameters": parameters,
            }
        self._declarations = declarations
        self.error = None
        return self.declarations

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        if name not in self._declarations:
            raise SkillToolsetError(f"Skill tool {name!r} is not declared")
        try:
            if inspect.iscoroutinefunction(self.provider.execute):
                result = await self.provider.execute(
                    name, arguments, caller_id=caller_id
                )
            else:
                result = await asyncio.to_thread(
                    self.provider.execute,
                    name,
                    arguments,
                    caller_id=caller_id,
                )
                if inspect.isawaitable(result):
                    result = await result
        except Exception as error:
            return ForgeToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"Skill tool {name!r} failed before the Host received a "
                            f"result: {error}"
                        ),
                    }
                ],
                is_error=True,
                details={
                    "error": "skill_tool_exception",
                    "tool": name,
                    "error_type": type(error).__name__,
                },
            )
        if not isinstance(result, ForgeToolResult):
            return ForgeToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"Skill tool {name!r} returned an invalid result object; "
                            "do not treat the operation as completed."
                        ),
                    }
                ],
                is_error=True,
                details={"error": "invalid_skill_tool_result", "tool": name},
            )
        details = result.details if isinstance(result.details, dict) else {}
        return ForgeToolResult(
            content=result.content,
            is_error=result.is_error,
            details=details,
        )

    async def close(self) -> None:
        close = getattr(self.provider, "close", None)
        if close is None:
            return
        try:
            result = close()
            if inspect.isawaitable(result):
                await result
        except Exception:
            # Closing a provider is best-effort during Host shutdown.
            pass


__all__ = [
    "SkillToolset",
    "SkillToolsetError",
    "load_skill_agent_tools",
]
