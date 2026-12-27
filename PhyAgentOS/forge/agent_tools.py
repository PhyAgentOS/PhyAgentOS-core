"""Present Forge Queries as model tools without adding a second Gateway client."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Sequence

from PhyAgentOS.forge.tool_client import (
    ForgeToolAPIError,
    ForgeToolAPITimeoutError,
    ForgeToolClient,
)

_DEFAULT_PARAMETERS = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ForgeQueryTool:
    """One read-only Forge Query exposed under a model-safe function name."""

    name: str
    tool_id: str
    description: str
    parameters: dict[str, Any]

    def declaration(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


@dataclass(frozen=True)
class ForgeToolResult:
    """Model-facing content plus the structured fact for programmatic callers."""

    content: list[dict[str, str]]
    is_error: bool
    details: dict[str, Any]


class ForgeQueryTools:
    """Discover and invoke the conversation's visible Forge Query tool set."""

    def __init__(
        self,
        client: ForgeToolClient,
        *,
        tool_ids: Sequence[str] | None = None,
        timeout_ms: int = 10_000,
        limit: int | None = None,
    ) -> None:
        self.client = client
        self.tool_ids = tuple(tool_ids) if tool_ids else None
        self.timeout_ms = timeout_ms
        self.limit = limit
        self._tools: dict[str, ForgeQueryTool] = {}

    @property
    def tools(self) -> list[ForgeQueryTool]:
        return list(self._tools.values())

    def get(self, model_name: str) -> ForgeQueryTool | None:
        return self._tools.get(model_name)

    async def discover(self) -> list[ForgeQueryTool]:
        specs: list[dict[str, Any]] = []
        if self.tool_ids is not None:
            for tool_id in self.tool_ids:
                response = await self.client.get_tool(tool_id)
                specs.append(_tool_spec(response, tool_id))
        else:
            response = await self.client.list_tools()
            data = response.get("data")
            entries = data.get("tools") if isinstance(data, dict) else None
            if not isinstance(entries, list):
                raise ForgeToolAPIError("Forge Gateway /tools did not return a tools list")
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                tool_id = entry.get("tool_id")
                if not isinstance(tool_id, str) or not tool_id:
                    continue
                if "semantics" not in entry or "input_schema" not in entry:
                    response = await self.client.get_tool(tool_id)
                    specs.append(_tool_spec(response, tool_id))
                else:
                    specs.append(entry)

        used: set[str] = set()
        tools: dict[str, ForgeQueryTool] = {}
        for spec in specs:
            if spec.get("semantics") != "query":
                continue
            tool_id = spec.get("tool_id")
            if not isinstance(tool_id, str) or not tool_id:
                continue
            name = _model_tool_name(tool_id, used)
            used.add(name)
            description = spec.get("description")
            if not isinstance(description, str) or not description:
                description = f"Read-only Forge Query {tool_id}."
            parameters = spec.get("input_schema")
            if not isinstance(parameters, dict):
                parameters = dict(_DEFAULT_PARAMETERS)
            tools[name] = ForgeQueryTool(
                name=name,
                tool_id=tool_id,
                description=description,
                parameters=parameters,
            )
            if self.limit is not None and len(tools) >= self.limit:
                break
        self._tools = tools
        return list(tools.values())

    async def invoke(
        self,
        tool: ForgeQueryTool,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        try:
            response = await self.client.invoke_query_tool(
                tool.tool_id,
                arguments,
                caller_id=caller_id,
                timeout_ms=self.timeout_ms,
            )
        except ForgeToolAPITimeoutError as error:
            return _error_result(
                tool,
                caller_id,
                "timeout",
                f"Forge Query {tool.tool_id} timed out; remote state is unknown. "
                "The query was not retried.",
                error,
            )
        except ForgeToolAPIError as error:
            detail = error.error_code or f"HTTP {error.status_code or 'unknown'}"
            return _error_result(
                tool,
                caller_id,
                "gateway_error",
                f"Forge Query {tool.tool_id} failed ({detail}): {error}",
                error,
            )

        data = response.get("data")
        if not isinstance(data, dict):
            return _error_result(
                tool,
                caller_id,
                "invalid_response",
                f"Forge Query {tool.tool_id} returned no data object.",
                None,
            )
        response_value = data.get("response", data)
        if not isinstance(response_value, dict):
            return _error_result(
                tool,
                caller_id,
                "invalid_response",
                f"Forge Query {tool.tool_id} returned no response object.",
                None,
            )
        outcome = response_value.get("outcome")
        result = response_value.get("result")
        result_status = result.get("status") if isinstance(result, dict) else None
        if outcome != "completed" or result_status != "succeeded":
            detail = json.dumps(
                response_value, ensure_ascii=False, indent=2, default=str
            )
            return ForgeToolResult(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f"Forge Query {tool.tool_id} did not complete successfully "
                            f"(outcome={outcome!r}, result.status={result_status!r}). "
                            "Do not treat HTTP success or execution admission as a "
                            "successful query.\n"
                            f"{detail}"
                        ),
                    }
                ],
                is_error=True,
                details={
                    "tool_id": tool.tool_id,
                    "semantics": "query",
                    "caller_id": caller_id,
                    "error": "query_not_successful",
                    "outcome": outcome,
                    "result_status": result_status,
                    "data": data,
                },
            )
        rendered = json.dumps(response_value, ensure_ascii=False, indent=2, default=str)
        return ForgeToolResult(
            content=[
                {
                    "type": "text",
                    "text": f"Forge Query {tool.tool_id} completed.\n{rendered}",
                }
            ],
            is_error=False,
            details={
                "tool_id": tool.tool_id,
                "semantics": "query",
                "caller_id": caller_id,
                "outcome": outcome,
                "result_status": result_status,
                "data": data,
            },
        )

    async def close(self) -> None:
        await self.client.close()


def _tool_spec(response: dict[str, Any], tool_id: str) -> dict[str, Any]:
    data = response.get("data")
    if not isinstance(data, dict):
        raise ForgeToolAPIError(f"Forge Tool {tool_id!r} returned no ToolSpec")
    return data


def _model_tool_name(tool_id: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", tool_id).strip("_") or "tool"
    name = f"forge_query_{base}"
    if len(name) > 64:
        digest = hashlib.sha1(tool_id.encode("utf-8")).hexdigest()[:8]
        name = f"{name[:55]}_{digest}"
    if name not in used:
        return name
    digest = hashlib.sha1(tool_id.encode("utf-8")).hexdigest()[:8]
    return f"{name[:55]}_{digest}"


def _error_result(
    tool: ForgeQueryTool,
    caller_id: str,
    kind: str,
    message: str,
    error: Exception | None,
) -> ForgeToolResult:
    details: dict[str, Any] = {
        "tool_id": tool.tool_id,
        "semantics": "query",
        "caller_id": caller_id,
        "error": kind,
    }
    if isinstance(error, ForgeToolAPIError):
        details["status_code"] = error.status_code
        details["error_code"] = error.error_code
        details["retryable"] = error.retryable
    return ForgeToolResult(
        content=[{"type": "text", "text": message}],
        is_error=True,
        details=details,
    )


__all__ = ["ForgeQueryTool", "ForgeQueryTools", "ForgeToolResult"]
