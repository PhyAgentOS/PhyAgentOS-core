"""Freeze one live Forge Runtime's ToolSpecs into a task-scoped allowlist.

The binding records the Skill/Runtime identity and the exact ToolSpec digest of
every callable tool. Every task-bound call revalidates the digest and the live
Tool context before it reaches the Gateway, so a replaced Skill or a rewritten
ToolSpec is rejected instead of being silently executed under the old task.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal, Protocol, Sequence

from pydantic import BaseModel, ConfigDict, Field

from PhyAgentOS.forge.tool_client import ForgeToolAPIError

ToolSemantics = Literal["query", "action", "session"]

_ALLOWED_SEMANTICS = frozenset({"query", "action", "session"})


class ForgeSkillBindingError(RuntimeError):
    """A Runtime or ToolSpec cannot be bound to the current task."""


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BoundToolSpec(_FrozenModel):
    """One tool allowlist entry with the ToolSpec digest seen at binding time."""

    tool_id: str = Field(min_length=1)
    semantics: ToolSemantics
    spec_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ready_at_binding: bool


class ForgeSkillBindingCandidate(_FrozenModel):
    """A validated snapshot that can be frozen later when a task is created."""

    candidate_id: str = Field(min_length=1)
    skill_name: str = Field(min_length=1)
    skill_version: str = Field(min_length=1)
    runtime_profile: str = Field(min_length=1)
    runtime_instance_id: str = Field(min_length=1)
    gateway_url: str = Field(min_length=1)
    gateway_identity: str | None = None
    required_tools: tuple[BoundToolSpec, ...]
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def tool(self, tool_id: str) -> BoundToolSpec | None:
        return next((item for item in self.required_tools if item.tool_id == tool_id), None)

    @property
    def tool_ids(self) -> tuple[str, ...]:
        return tuple(item.tool_id for item in self.required_tools)


class ForgeSkillBinding(_FrozenModel):
    """The immutable Runtime and tool identity recorded on an AgentTask."""

    version: Literal["forge_skill_binding_v2"] = "forge_skill_binding_v2"
    binding_id: str = Field(min_length=1)
    skill_name: str = Field(min_length=1)
    skill_version: str = Field(min_length=1)
    runtime_profile: str = Field(min_length=1)
    runtime_instance_id: str = Field(min_length=1)
    gateway_url: str = Field(min_length=1)
    gateway_identity: str | None = None
    required_tools: tuple[BoundToolSpec, ...]
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def tool(self, tool_id: str) -> BoundToolSpec | None:
        return next((item for item in self.required_tools if item.tool_id == tool_id), None)

    @property
    def tool_ids(self) -> tuple[str, ...]:
        return tuple(item.tool_id for item in self.required_tools)


class ForgeRuntimeLike(Protocol):
    """The fields a live Skill Runtime must expose for binding."""

    skill_name: str
    skill_version: str
    profile: str
    runtime_instance_id: str
    gateway_url: str
    gateway_identity: str | None
    client: Any


def canonical_sha256(value: Any) -> str:
    """Hash a JSON value with a stable spelling."""
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ForgeSkillBindingResolver:
    """Preview, freeze, and revalidate one live Runtime's tool allowlist."""

    def __init__(self, runtime: Any | None = None) -> None:
        self.runtime = runtime
        self._candidates: dict[str, ForgeSkillBindingCandidate] = {}

    async def preview(
        self,
        tool_ids: Sequence[str],
        *,
        runtime: Any | None = None,
    ) -> ForgeSkillBindingCandidate:
        """Validate the live ToolSpecs and return a candidate to freeze later."""
        active = self._require_runtime(runtime)
        identities = _normalize_tool_ids(tool_ids)
        tools: list[BoundToolSpec] = []
        for tool_id in identities:
            spec = await _read_tool_spec(active.client, tool_id)
            semantics = spec.get("semantics")
            if semantics not in _ALLOWED_SEMANTICS:
                raise ForgeSkillBindingError(
                    f"Forge Tool {tool_id!r} has unsupported semantics {semantics!r}"
                )
            _validate_tool_spec_shape(spec, tool_id)
            context = await _read_tool_context(active.client, tool_id)
            if context.get("ready") is not True or context.get("binding_error") is not None:
                raise ForgeSkillBindingError(f"Forge Tool {tool_id!r} is not ready")
            tools.append(
                BoundToolSpec(
                    tool_id=tool_id,
                    semantics=semantics,
                    spec_sha256=canonical_sha256(spec),
                    ready_at_binding=True,
                )
            )
        runtime_identity = _runtime_identity(active)
        seed = {
            **runtime_identity,
            "tools": [item.model_dump(mode="json") for item in tools],
        }
        candidate = ForgeSkillBindingCandidate(
            candidate_id=f"candidate_{canonical_sha256(seed)[:20]}",
            skill_name=runtime_identity["skill_name"],
            skill_version=runtime_identity["skill_version"],
            runtime_profile=runtime_identity["runtime_profile"],
            runtime_instance_id=runtime_identity["runtime_instance_id"],
            gateway_url=runtime_identity["gateway_url"],
            gateway_identity=runtime_identity["gateway_identity"],
            required_tools=tuple(tools),
        )
        self._candidates[candidate.candidate_id] = candidate
        return candidate

    async def freeze(
        self,
        candidate: ForgeSkillBindingCandidate,
        *,
        task_id: str | None = None,
        runtime: Any | None = None,
    ) -> ForgeSkillBinding:
        """Revalidate a candidate and freeze it for a task."""
        resolved_runtime = runtime if runtime is not None else self.runtime
        if (
            resolved_runtime is None
            and self._candidates.get(candidate.candidate_id) is None
        ):
            raise ForgeSkillBindingError("binding candidate is missing or expired")
        active = self._require_runtime(resolved_runtime)
        current = await self.preview(candidate.tool_ids, runtime=active)
        if _candidate_payload(current) != _candidate_payload(candidate):
            raise ForgeSkillBindingError(
                "Skill Runtime or ToolSpec changed after preview; start a new task"
            )
        payload = _candidate_payload(current)
        payload["task_id"] = task_id or ""
        return ForgeSkillBinding(
            binding_id=f"binding_{canonical_sha256(payload)[:24]}",
            skill_name=current.skill_name,
            skill_version=current.skill_version,
            runtime_profile=current.runtime_profile,
            runtime_instance_id=current.runtime_instance_id,
            gateway_url=current.gateway_url,
            gateway_identity=current.gateway_identity,
            required_tools=current.required_tools,
        )

    async def validate_tool(
        self,
        binding: ForgeSkillBinding,
        tool_id: str,
        semantics: ToolSemantics,
        *,
        runtime: Any | None = None,
    ) -> BoundToolSpec:
        """Revalidate the Runtime identity, allowlist and live ToolSpec."""
        active = self._require_runtime(runtime)
        _assert_runtime_binding(binding, active)
        return await validate_bound_tool(
            binding,
            tool_id,
            semantics,
            client=active.client,
        )

    def _require_runtime(self, runtime: Any | None) -> Any:
        active = runtime if runtime is not None else self.runtime
        if active is None:
            raise ForgeSkillBindingError("no live Forge Skill runtime is available")
        _runtime_identity(active)
        return active


async def validate_bound_tool(
    binding: ForgeSkillBinding,
    tool_id: str,
    semantics: ToolSemantics,
    *,
    client: Any,
) -> BoundToolSpec:
    """Validate one task-bound call against the frozen binding and live Gateway."""
    bound = binding.tool(tool_id)
    if bound is None:
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} is not in the task's Skill allowlist"
        )
    if bound.semantics != semantics:
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} is {bound.semantics}, not {semantics}"
        )
    spec = await _read_tool_spec(client, tool_id)
    _validate_tool_spec_shape(spec, tool_id)
    if canonical_sha256(spec) != bound.spec_sha256:
        raise ForgeSkillBindingError(
            f"Forge ToolSpec {tool_id!r} changed after the task was bound"
        )
    context = await _read_tool_context(client, tool_id)
    if context.get("ready") is not True or context.get("binding_error") is not None:
        raise ForgeSkillBindingError(f"Forge Tool {tool_id!r} is no longer ready")
    return bound


def _runtime_identity(runtime: Any) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for name in (
        "skill_name",
        "skill_version",
        "runtime_profile",
        "runtime_instance_id",
        "gateway_url",
    ):
        value = getattr(runtime, name, None)
        if name == "runtime_profile":
            value = getattr(runtime, "profile", value)
        if not isinstance(value, str) or not value.strip():
            raise ForgeSkillBindingError(f"Forge Runtime is missing {name}")
        values[name] = value.strip()
    identity = getattr(runtime, "gateway_identity", None)
    if identity is not None and (not isinstance(identity, str) or not identity):
        raise ForgeSkillBindingError("Forge Runtime has an invalid gateway_identity")
    values["gateway_identity"] = identity
    if getattr(runtime, "client", None) is None:
        raise ForgeSkillBindingError("Forge Runtime has no Gateway client")
    return values


def assert_binding_runtime(binding: ForgeSkillBinding, runtime: Any) -> None:
    """Reject a frozen binding that does not match the live Runtime identity."""
    _assert_runtime_binding(binding, runtime)


def task_scoped_binding(binding: ForgeSkillBinding, task_id: str) -> ForgeSkillBinding:
    """Derive the final binding identity for one task.

    A candidate or activation binding can be frozen before the task exists. The
    task-scoped id keeps the same Runtime/ToolSpec facts while making the
    binding identity unique to the task that records it.
    """
    payload = {
        "skill_name": binding.skill_name,
        "skill_version": binding.skill_version,
        "runtime_profile": binding.runtime_profile,
        "runtime_instance_id": binding.runtime_instance_id,
        "gateway_url": binding.gateway_url,
        "gateway_identity": binding.gateway_identity,
        "required_tools": [
            item.model_dump(mode="json")
            for item in sorted(binding.required_tools, key=lambda item: item.tool_id)
        ],
        "task_id": task_id,
    }
    return binding.model_copy(
        update={"binding_id": f"binding_{canonical_sha256(payload)[:24]}"}
    )


def _assert_runtime_binding(binding: ForgeSkillBinding, runtime: Any) -> None:
    observed = _runtime_identity(runtime)
    expected = {
        "skill_name": binding.skill_name,
        "skill_version": binding.skill_version,
        "runtime_profile": binding.runtime_profile,
        "runtime_instance_id": binding.runtime_instance_id,
        "gateway_url": binding.gateway_url,
        "gateway_identity": binding.gateway_identity,
    }
    if observed != expected:
        raise ForgeSkillBindingError(
            "the AgentTask Forge Runtime binding is no longer active"
        )


def _normalize_tool_ids(tool_ids: Sequence[str]) -> tuple[str, ...]:
    if isinstance(tool_ids, (str, bytes)):
        raise TypeError("tool_ids must be a sequence of tool identifiers")
    values: list[str] = []
    for value in tool_ids:
        if not isinstance(value, str) or not value.strip():
            raise ForgeSkillBindingError("tool_ids must contain non-empty strings")
        normalized = value.strip()
        if normalized not in values:
            values.append(normalized)
    if not values:
        raise ForgeSkillBindingError("at least one Forge Tool is required")
    return tuple(sorted(values))


def _validate_tool_spec_shape(spec: dict[str, Any], tool_id: str) -> None:
    observed = spec.get("tool_id")
    if observed is not None and observed != tool_id:
        raise ForgeSkillBindingError(
            f"Forge ToolSpec identity mismatch: requested {tool_id!r}, got {observed!r}"
        )
    schema = spec.get("input_schema")
    if schema is not None and not isinstance(schema, dict):
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} has an invalid input_schema"
        )
    if spec.get("semantics") == "query":
        endpoint_id = spec.get("endpoint_id")
        operation = spec.get("operation")
        if not isinstance(endpoint_id, str) or not endpoint_id:
            raise ForgeSkillBindingError(
                f"Forge Query {tool_id!r} has no endpoint binding"
            )
        if not isinstance(operation, str) or not operation:
            raise ForgeSkillBindingError(
                f"Forge Query {tool_id!r} has no operation binding"
            )


async def _read_tool_spec(client: Any, tool_id: str) -> dict[str, Any]:
    if not isinstance(tool_id, str) or not tool_id:
        raise ForgeSkillBindingError("Forge Tool identifier must be a non-empty string")
    try:
        response = await client.get_tool(tool_id)
    except ForgeToolAPIError as error:
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} ToolSpec is unavailable: {error}"
        ) from error
    data = response.get("data")
    if not isinstance(data, dict):
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} returned no ToolSpec"
        )
    return data


async def _read_tool_context(client: Any, tool_id: str) -> dict[str, Any]:
    try:
        response = await client.get_tool_context(tool_id)
    except ForgeToolAPIError as error:
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} context is unavailable: {error}"
        ) from error
    data = response.get("data")
    if not isinstance(data, dict):
        raise ForgeSkillBindingError(
            f"Forge Tool {tool_id!r} returned no context"
        )
    return data


def _candidate_payload(candidate: ForgeSkillBindingCandidate) -> dict[str, Any]:
    return {
        "skill_name": candidate.skill_name,
        "skill_version": candidate.skill_version,
        "runtime_profile": candidate.runtime_profile,
        "runtime_instance_id": candidate.runtime_instance_id,
        "gateway_url": candidate.gateway_url,
        "gateway_identity": candidate.gateway_identity,
        "required_tools": [
            item.model_dump(mode="json")
            for item in sorted(candidate.required_tools, key=lambda item: item.tool_id)
        ],
    }


__all__ = [
    "BoundToolSpec",
    "ForgeRuntimeLike",
    "ForgeSkillBinding",
    "ForgeSkillBindingCandidate",
    "ForgeSkillBindingError",
    "ForgeSkillBindingResolver",
    "ToolSemantics",
    "assert_binding_runtime",
    "canonical_sha256",
    "task_scoped_binding",
    "validate_bound_tool",
]
