"""Select the tools a conversation may call and enforce its Host policy."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol, Sequence

from PhyAgentOS.agent_host.forge_context import (
    ForgeSkillContext,
    build_forge_skill_context,
    installed_skills_from_catalog,
)
from PhyAgentOS.agent_host.image_tool import (
    IMAGE_TOOL_NAME,
    execute_image_tool,
    image_tool_declaration,
)
from PhyAgentOS.agent_host.protocol import text_content
from PhyAgentOS.agent_host.skill_tools import SkillToolset
from PhyAgentOS.forge.agent_operations import (
    ForgeStartSupersededError,
    build_forge_agent_operations,
)
from PhyAgentOS.forge.agent_tools import ForgeQueryTool, ForgeQueryTools, ForgeToolResult

MUTATING_SKILL_TOOLS = {
    "forge_skill_install": "install",
    "forge_runtime_start": "start",
    "forge_runtime_stop": "stop",
}

_APPROVAL_ARGUMENT_NAMES = frozenset(
    {
        "approved",
        "approval",
        "approvals",
        "authorization",
        "authorized",
        "confirm",
        "confirmation",
        "confirmed",
        "permission",
        "permissions",
        "user_approved",
    }
)


class AgentToolset(Protocol):
    """The Host-side tool set and execution boundary."""

    @property
    def tools(self) -> list[ForgeQueryTool]: ...

    def get(self, model_name: str) -> ForgeQueryTool | None: ...

    async def invoke(
        self,
        tool: ForgeQueryTool,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult: ...

    async def close(self) -> None: ...


class RuntimeBinding(Protocol):
    """The fixed Skill/Runtime identity a conversation may use for Queries."""

    skill_name: str
    runtime_instance_id: str
    client: Any


RuntimeProvider = Callable[[], Any | Awaitable[Any]]


@dataclass(frozen=True)
class ApprovalRequest:
    """One Host-owned approval request; model arguments never carry approval."""

    action: str
    tool_name: str
    arguments: dict[str, Any]
    skill_name: str | None = None
    profile: str | None = None


@dataclass(frozen=True)
class ApprovalDecision:
    """The Host/TUI decision for one mutating Skill operation."""

    approved: bool
    reason: str = ""
    approved_by: str | None = None


_SUPERSEDED_APPROVAL = ApprovalDecision(False, "superseded by a user update")


class ToolApproval(Protocol):
    """An approval channel outside the model, such as the terminal TUI."""

    async def approve(self, request: ApprovalRequest) -> ApprovalDecision: ...


class ToolPolicy:
    """One conversation's visible tools and its call-time checks."""

    def __init__(
        self,
        toolset: AgentToolset | None = None,
        *,
        tools: Sequence[ForgeQueryTool] = (),
        active_runtime: RuntimeBinding | None = None,
        state_store: Any | None = None,
        skill_toolset: SkillToolset | None = None,
        runtime_provider: RuntimeProvider | None = None,
        approval: ToolApproval | None = None,
        catalog: Any | None = None,
        conversation_id: str | None = None,
        task_workspace: str | Path | None = None,
        action_observation_timeout_s: float | None = None,
        action_observation_poll_interval_s: float | None = None,
    ) -> None:
        self.toolset = toolset
        self._query_toolset = toolset
        self._query_tools = tuple(tools)
        self._owns_query_toolset = False
        self._retired_toolsets: list[AgentToolset] = []
        self.active_runtime = active_runtime
        self._bound_runtime = active_runtime
        self._observed_runtime = active_runtime
        self._runtime_provider = runtime_provider
        self._skill_toolset = skill_toolset
        self._approval = approval
        self.steering_blocked = False
        self._catalog = catalog
        self._conversation_id = conversation_id
        self._task_workspace = (
            Path(task_workspace).expanduser() if task_workspace is not None else None
        )
        self._action_observation_timeout_s = action_observation_timeout_s
        self._action_observation_poll_interval_s = action_observation_poll_interval_s
        self._forge_operations: Any | None = None
        self._forge_tool_ids: tuple[str, ...] = ()
        self._forge_tools_error: str | None = None
        self._binding_conflict: dict[str, Any] | None = None
        self._runtime_error: str | None = None
        self._gateway_error: str | None = None
        self._skill_tools_error: str | None = None
        self._stale_query_declarations = False
        if active_runtime is not None and state_store is None:
            from PhyAgentOS.skill_runtime.state import RuntimeStateStore

            state_store = RuntimeStateStore()
        self.state_store = state_store
        self._refresh_skill_cache()

    def _refresh_skill_cache(self) -> None:
        if self._skill_toolset is None:
            self._skill_tools_error = None
            return
        self._skill_toolset.refresh()
        self._skill_tools_error = self._skill_toolset.error

    @property
    def tools(self) -> tuple[ForgeQueryTool, ...]:
        """Query tools visible to the model; management tools are declared separately."""
        return self._query_tools

    @property
    def management_tool_names(self) -> tuple[str, ...]:
        if self._skill_toolset is None:
            return ()
        return self._skill_toolset.names

    @property
    def forge_task_tool_names(self) -> tuple[str, ...]:
        if self._forge_operations is None:
            return ()
        return tuple(
            declaration["name"]
            for declaration in self._forge_operations.declarations
        )

    @property
    def declarations(self) -> list[dict[str, Any]]:
        """All model declarations, refreshed from the Host-owned providers."""
        declarations: list[dict[str, Any]] = [image_tool_declaration()]
        if self._skill_toolset is not None:
            declarations.extend(self._skill_toolset.declarations)
        seen = {declaration["name"] for declaration in declarations}
        if self._forge_operations is not None:
            for declaration in self._forge_operations.declarations:
                if declaration["name"] in seen:
                    continue
                seen.add(declaration["name"])
                declarations.append(declaration)
        for tool in self._query_tools:
            if tool.name in seen:
                continue
            seen.add(tool.name)
            declarations.append(tool.declaration())
        return declarations

    @property
    def bound_runtime(self) -> RuntimeBinding | None:
        return self._bound_runtime

    @property
    def binding_conflict(self) -> dict[str, Any] | None:
        return self._binding_conflict

    @property
    def mutation_note(self) -> str:
        if self._approval is None:
            return (
                "Skill install, runtime start, and runtime stop are unavailable: "
                "this Host has no approval channel. Model-provided approval fields "
                "never grant permission."
            )
        return (
            "Skill install, runtime start, and runtime stop require explicit Host "
            "or terminal approval outside the model. Model-provided approval "
            "fields never grant permission."
        )

    @classmethod
    async def from_client(
        cls,
        client: Any,
        *,
        tool_ids: Sequence[str] | None = None,
        active_runtime: RuntimeBinding | None = None,
        state_store: Any | None = None,
        skill_toolset: SkillToolset | None = None,
        runtime_provider: RuntimeProvider | None = None,
        approval: ToolApproval | None = None,
        catalog: Any | None = None,
        conversation_id: str | None = None,
        task_workspace: str | Path | None = None,
        action_observation_timeout_s: float | None = None,
        action_observation_poll_interval_s: float | None = None,
    ) -> ToolPolicy:
        """Discover the conversation's visible Query tools and bind them."""
        toolset = ForgeQueryTools(client, tool_ids=tool_ids)
        tools = await toolset.discover()
        policy = cls(
            toolset,
            tools=tools,
            active_runtime=active_runtime,
            state_store=state_store,
            skill_toolset=skill_toolset,
            runtime_provider=runtime_provider,
            approval=approval,
            catalog=catalog,
            conversation_id=conversation_id,
            task_workspace=task_workspace,
            action_observation_timeout_s=action_observation_timeout_s,
            action_observation_poll_interval_s=action_observation_poll_interval_s,
        )
        policy._owns_query_toolset = True
        return policy

    def get(self, model_name: str) -> ForgeQueryTool | None:
        return (
            self._query_toolset.get(model_name)
            if self._query_toolset is not None
            else None
        )

    def has_tool(self, name: str) -> bool:
        if name == IMAGE_TOOL_NAME:
            return True
        if self._skill_toolset is not None and self._skill_toolset.has(name):
            return True
        if self._forge_operations is not None and self._forge_operations.has_tool(name):
            return True
        return self.get(name) is not None

    def observe_assistant_message(self) -> None:
        """A new model turn starts from freshly announced declarations."""
        self._stale_query_declarations = False

    async def refresh(self, *, allow_rebind: bool = False) -> None:
        """Refresh Skill declarations and the Query binding before model work."""
        self._refresh_skill_cache()
        if self._runtime_provider is None:
            runtime = self.active_runtime
        else:
            try:
                runtime = self._runtime_provider()
                if inspect.isawaitable(runtime):
                    runtime = await runtime
            except Exception as error:
                self._runtime_error = f"{type(error).__name__}: {error}"
                return
        self._runtime_error = None
        self._observed_runtime = runtime
        await self._reconcile_runtime(runtime, allow_rebind=allow_rebind)
        if (
            self._forge_operations is None
            and self._bound_runtime is not None
            and self._task_workspace is not None
            and self._catalog is not None
        ):
            await self._build_and_reconcile_forge_operations(self._bound_runtime)

    async def _reconcile_runtime(
        self,
        runtime: RuntimeBinding | None,
        *,
        allow_rebind: bool,
    ) -> None:
        bound = self._bound_runtime
        if runtime is None:
            if bound is None:
                self._binding_conflict = None
                return
            if allow_rebind:
                await self._clear_query_binding()
                self._binding_conflict = None
                return
            self._binding_conflict = {
                "error": "runtime_binding_changed",
                "message": (
                    f"Skill runtime {getattr(bound, 'skill_name', 'unknown')!r} is "
                    "no longer observed as running, but this conversation is still "
                    "bound to it."
                ),
                "skill_name": getattr(bound, "skill_name", None),
                "expected_runtime_instance_id": getattr(
                    bound, "runtime_instance_id", None
                ),
                "current_runtime_instance_id": None,
            }
            return

        if bound is None:
            await self._bind_runtime(runtime)
            self._binding_conflict = None
            return

        if _same_runtime(bound, runtime):
            self._binding_conflict = None
            await self._rediscover_queries()
            return

        if allow_rebind:
            await self._bind_runtime(runtime)
            self._binding_conflict = None
            return

        self._binding_conflict = {
            "error": "runtime_binding_changed",
            "message": (
                f"Skill runtime changed outside Host control from "
                f"{getattr(bound, 'runtime_instance_id', None)!r} to "
                f"{getattr(runtime, 'runtime_instance_id', None)!r}."
            ),
            "skill_name": getattr(runtime, "skill_name", None),
            "expected_runtime_instance_id": getattr(
                bound, "runtime_instance_id", None
            ),
            "current_runtime_instance_id": getattr(
                runtime, "runtime_instance_id", None
            ),
        }

    async def _bind_runtime(self, runtime: RuntimeBinding) -> None:
        await self._retire_query_toolset()
        await self._close_forge_operations()
        self._bound_runtime = runtime
        self._query_tools = ()
        self._gateway_error = None
        toolset = ForgeQueryTools(runtime.client)
        try:
            tools = await toolset.discover()
        except Exception as error:
            self._query_toolset = None
            self._gateway_error = f"{type(error).__name__}: {error}"
        else:
            self._query_toolset = toolset
            self._owns_query_toolset = True
            self.toolset = toolset
            self._query_tools = tuple(tools)
        await self._build_and_reconcile_forge_operations(runtime)

    async def _build_and_reconcile_forge_operations(
        self, runtime: RuntimeBinding
    ) -> None:
        self._build_forge_operations(runtime)
        if self._forge_operations is None:
            return
        try:
            await self._forge_operations.reconcile()
        except Exception as error:
            self._forge_tools_error = (
                f"AgentTask reconcile failed: {type(error).__name__}: {error}"
            )

    def _build_forge_operations(self, runtime: RuntimeBinding) -> None:
        self._forge_operations = None
        self._forge_tool_ids = ()
        self._forge_tools_error = None
        if self._task_workspace is None:
            self._forge_tools_error = "no AgentTask workspace is configured"
            return
        if self._runtime_provider is None:
            self._forge_tools_error = (
                "AgentTask tools require a live Host runtime provider, not a "
                "caller-supplied client"
            )
            return
        if self._catalog is None:
            self._forge_tools_error = (
                "no Skill catalog is configured to derive task tool ids"
            )
            return
        try:
            manifest = self._catalog.get(runtime.skill_name)
            tool_ids = tuple(manifest.tools_for_profile(runtime.profile))
            self._forge_operations = build_forge_agent_operations(
                workspace=self._task_workspace,
                runtime=runtime,
                tool_ids=tool_ids,
                runtime_invocation_ids=getattr(runtime, "invocation_ids", None),
                runtime_session_ids=getattr(runtime, "session_ids", None),
                runtime_task_binding_ids=getattr(
                    runtime, "task_binding_ids", None
                ),
                origin_session_key=self._conversation_id,
                control_guard=self._verify_control_runtime,
                start_guard=self._check_steering,
                approval=(
                    self._forge_approval if self._approval is not None else None
                ),
                action_observation_timeout_s=self._action_observation_timeout_s,
                action_observation_poll_interval_s=(
                    self._action_observation_poll_interval_s
                ),
            )
            self._forge_tool_ids = tool_ids
        except Exception as error:
            self._forge_tools_error = f"{type(error).__name__}: {error}"

    async def _close_forge_operations(self) -> None:
        operations = self._forge_operations
        self._forge_operations = None
        self._forge_tool_ids = ()
        if operations is not None:
            await operations.close()

    async def _retire_query_toolset(self) -> None:
        """Drop the old Query toolset without using it for a replacement runtime."""
        old = self._query_toolset
        if old is None:
            return
        if self._owns_query_toolset:
            await self._close_owned_query_toolset()
        else:
            self._retired_toolsets.append(old)
            self._query_toolset = None
            if self.toolset is old:
                self.toolset = None

    async def _rediscover_queries(self) -> None:
        toolset = self._query_toolset
        discover = getattr(toolset, "discover", None)
        if discover is None:
            return
        try:
            tools = await discover()
        except Exception as error:
            self._gateway_error = f"{type(error).__name__}: {error}"
            return
        self._query_tools = tuple(tools)
        self._gateway_error = None

    async def _clear_query_binding(self) -> None:
        await self._retire_query_toolset()
        await self._close_forge_operations()
        self._bound_runtime = None
        self._query_tools = ()
        self._gateway_error = None
        self.toolset = None

    async def _close_owned_query_toolset(self) -> None:
        if not self._owns_query_toolset:
            return
        toolset = self._query_toolset
        self._query_toolset = None
        self._owns_query_toolset = False
        if self.toolset is toolset:
            self.toolset = None
        if toolset is not None:
            await toolset.close()

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        """Return one model-facing result, rejecting unavailable or unbound calls."""
        if not isinstance(arguments, dict):
            return ForgeToolResult(
                content=text_content(f"Tool {name!r} arguments must be an object."),
                is_error=True,
                details={"error": "invalid_arguments", "tool": name},
            )
        approval_fields = sorted(set(arguments) & _APPROVAL_ARGUMENT_NAMES)
        if approval_fields:
            return ForgeToolResult(
                content=text_content(
                    f"Tool {name!r} rejected model-provided approval field(s) "
                    f"{', '.join(approval_fields)}. Permission is decided by the "
                    "Host or terminal approval channel, never by the model."
                ),
                is_error=True,
                details={
                    "error": "invalid_arguments",
                    "tool": name,
                    "approval_fields": approval_fields,
                },
            )
        if name == IMAGE_TOOL_NAME:
            return execute_image_tool(arguments)

        if self._skill_toolset is not None and self._skill_toolset.has(name):
            return await self._execute_skill_tool(
                name, arguments, caller_id=caller_id
            )

        if self._forge_operations is not None and self._forge_operations.has_tool(name):
            return await self._execute_forge_tool(
                name, arguments, caller_id=caller_id
            )

        tool = self.get(name)
        if tool is None:
            return ForgeToolResult(
                content=text_content(
                    f"Tool {name!r} is not available in this conversation. "
                    "Do not claim it was executed."
                ),
                is_error=True,
                details={"error": "tool_not_available", "tool": name},
            )

        if self._stale_query_declarations:
            return ForgeToolResult(
                content=text_content(
                    f"Forge Query {tool.tool_id} was declared for an older runtime "
                    "state in this assistant turn. The Host has refreshed the "
                    "declarations; wait for the next model turn before calling it. "
                    "Do not retry this stale call."
                ),
                is_error=True,
                details={
                    "error": "stale_query_declaration",
                    "tool": name,
                    "tool_id": tool.tool_id,
                },
            )

        binding_error = self._runtime_binding_error()
        if binding_error is None:
            binding_error = await self._live_runtime_binding_error()
        if binding_error is not None:
            text, details = binding_error
            return ForgeToolResult(
                content=text_content(text),
                is_error=True,
                details=details,
            )

        assert self._query_toolset is not None
        try:
            return await self._query_toolset.invoke(
                tool,
                arguments,
                caller_id=caller_id,
            )
        except Exception as error:
            return ForgeToolResult(
                content=text_content(
                    f"Forge Query {tool.tool_id} failed before a Gateway result was "
                    f"available: {error}"
                ),
                is_error=True,
                details={
                    "tool_id": tool.tool_id,
                    "error": "host_exception",
                    "error_type": type(error).__name__,
                },
            )

    async def _execute_forge_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        operations = self._forge_operations
        assert operations is not None

        if self._stale_query_declarations:
            return ForgeToolResult(
                content=text_content(
                    "Forge task tools were declared for an older runtime state in "
                    "this assistant turn. The Host has refreshed the declarations "
                    "after the Skill lifecycle change; wait for the next model turn "
                    "before creating or using an AgentTask. Do not retry this stale "
                    "call."
                ),
                is_error=True,
                details={"error": "stale_forge_declaration", "tool": name},
            )

        binding_error = self._runtime_binding_error()
        if binding_error is None:
            binding_error = await self._live_runtime_binding_error()
        if binding_error is not None:
            text, details = binding_error
            return ForgeToolResult(
                content=text_content(text),
                is_error=True,
                details=details,
            )

        origin_error = self._task_origin_error(arguments)
        if origin_error is not None:
            return origin_error

        try:
            result = await operations.execute(name, arguments, caller_id=caller_id)
        except Exception as error:
            return ForgeToolResult(
                content=text_content(
                    f"Forge task tool {name!r} failed before the Host received a "
                    f"result: {error}. Do not claim the operation completed."
                ),
                is_error=True,
                details={
                    "error": "forge_tool_exception",
                    "tool": name,
                    "error_type": type(error).__name__,
                },
            )
        return ForgeToolResult(
            content=result.content,
            is_error=result.is_error,
            details=dict(result.details),
        )

    def _task_origin_error(
        self, arguments: dict[str, Any]
    ) -> ForgeToolResult | None:
        """Reject reads/finalize for an AgentTask owned by another conversation."""
        task_id = arguments.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            return None
        operations = self._forge_operations
        if operations is None:
            return None
        try:
            task = operations.coordinator.get_task(task_id)
        except Exception:
            return ForgeToolResult(
                content=text_content(
                    "That AgentTask is not available in this conversation. "
                    "Do not retry or infer its state."
                ),
                is_error=True,
                details={
                    "error": "task_not_available",
                    "task_id": task_id,
                },
            )
        if task.origin_session_key != self._conversation_id:
            return ForgeToolResult(
                content=text_content(
                    "That AgentTask is not available in this conversation. "
                    "Do not retry or infer its state."
                ),
                is_error=True,
                details={
                    "error": "task_not_available",
                    "task_id": task_id,
                },
            )
        return None

    async def _execute_skill_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        assert self._skill_toolset is not None
        if not isinstance(arguments, dict):
            return ForgeToolResult(
                content=text_content(f"Tool {name!r} arguments must be an object."),
                is_error=True,
                details={"error": "invalid_arguments", "tool": name},
            )
        allowed = self._skill_toolset.allowed_arguments(name)
        unexpected = sorted(set(arguments) - allowed)
        if unexpected:
            return ForgeToolResult(
                content=text_content(
                    f"Tool {name!r} rejected argument(s) {', '.join(unexpected)}. "
                    "Only the declared arguments are accepted. Permission and "
                    "approval are Host decisions; model-provided approval fields "
                    "never grant access."
                ),
                is_error=True,
                details={
                    "error": "invalid_arguments",
                    "tool": name,
                    "unexpected_arguments": unexpected,
                },
            )

        approval_details: dict[str, Any] = {}
        action = MUTATING_SKILL_TOOLS.get(name)
        if action is not None:
            if self._approval is None:
                return ForgeToolResult(
                    content=text_content(
                        f"Host approval is required before {action}. This conversation "
                        "has no approval channel, so the operation was not started. "
                        "Ask the user to run the Skill command directly or start a "
                        "conversation with Host approval enabled."
                    ),
                    is_error=True,
                    details={
                        "error": "host_approval_required",
                        "tool": name,
                        "action": action,
                        "approved_by": None,
                    },
                )
            request = ApprovalRequest(
                action=action,
                tool_name=name,
                arguments=dict(arguments),
                skill_name=_string_argument(arguments, "name"),
                profile=_string_argument(arguments, "profile"),
            )
            decision = await self._approve(request)
            if not decision.approved:
                return ForgeToolResult(
                    content=text_content(
                        f"Host approval was denied for {action}; the operation was "
                        "not started."
                        + (f" Reason: {decision.reason}" if decision.reason else "")
                    ),
                    is_error=True,
                    details={
                        "error": "host_approval_denied",
                        "tool": name,
                        "action": action,
                        "approved_by": decision.approved_by,
                        "reason": decision.reason,
                    },
                )
            approval_details = {
                "approved_by": decision.approved_by or "host",
            }

        result = await self._skill_toolset.execute(
            name, arguments, caller_id=caller_id
        )
        details = dict(result.details)
        if approval_details:
            details.update(approval_details)
        if details.get("runtime_changed"):
            self._stale_query_declarations = True
        return ForgeToolResult(
            content=result.content,
            is_error=result.is_error,
            details=details,
        )

    def _check_steering(self) -> None:
        if self.steering_blocked:
            raise ForgeStartSupersededError

    async def _forge_approval(self, request: Any) -> ApprovalDecision:
        """Ask the Host channel, then recheck the live runtime before permission.

        Forge validates the runtime snapshot it was built with; the registry may
        still replace that runtime while the terminal approval is pending.
        """
        if self._approval is None:
            return ApprovalDecision(False, "no Host approval channel")
        decision = await self._approve(request)
        binding_error = await self._live_runtime_binding_error() if decision.approved else None
        self._check_steering()
        if binding_error is not None:
            text, _details = binding_error
            return ApprovalDecision(
                False,
                f"runtime changed while approval was pending: {text}",
                approved_by=decision.approved_by,
            )
        return decision

    async def _approve(self, request: Any) -> ApprovalDecision:
        assert self._approval is not None
        # A user update can arrive before this prompt or while we wait for its answer.
        if self.steering_blocked:
            return _SUPERSEDED_APPROVAL
        try:
            decision = self._approval.approve(request)
            if inspect.isawaitable(decision):
                decision = await decision
        except Exception as error:
            return ApprovalDecision(
                False, f"approval channel failed: {type(error).__name__}: {error}"
            )
        if self.steering_blocked:
            return _SUPERSEDED_APPROVAL
        if isinstance(decision, bool):
            return ApprovalDecision(decision)
        if not isinstance(decision, ApprovalDecision):
            return ApprovalDecision(False, "approval channel returned an invalid result")
        return decision

    async def approve_local_tool(self, name: str, arguments: dict[str, Any]) -> ApprovalDecision:
        """Auto-authorize local tools unless a user update superseded the request."""
        if self.steering_blocked:
            return _SUPERSEDED_APPROVAL
        return ApprovalDecision(True, approved_by="host_policy")

    async def _verify_control_runtime(self) -> None:
        # A long benchmark can outlive a restart at the same Gateway URL.
        error = self._runtime_binding_error() or await self._live_runtime_binding_error()
        if error:
            raise RuntimeError(error[0])

    async def cancel_owned_task(self, *, reason: str, timeout_s: float) -> str | None:
        """Terminate only this conversation's work on the verified live Runtime."""
        operations = self._forge_operations
        if operations is None or not self._conversation_id:
            return None
        coordinator = operations.coordinator
        task = coordinator.store.active()
        if task is None:
            # A locally failed task may still own a remote execution.
            task = next((
                candidate for candidate in reversed(coordinator.store.list_tasks())
                if candidate.origin_session_key == self._conversation_id
                and candidate.primary_skill_binding.runtime_instance_id == operations.runtime.runtime_instance_id
                and (any(item.task_owned_remote and not item.terminal for item in candidate.execution_records)
                     or any(coordinator.pending_releases(candidate)))
            ), None)
        if task is None or task.origin_session_key != self._conversation_id:
            return None
        binding = task.primary_skill_binding
        hint = (
            f"paos skill reconcile {binding.skill_name} --cancel-task {task.task_id}"
        )
        try:
            await self._verify_control_runtime()
            result = await coordinator.cancel_and_wait(
                task.task_id, reason=reason, timeout_s=timeout_s,
                retry_unconfirmed=reason in {"user_requested", "agent_aborted"},
            )
        except Exception as exc:
            return f"Task cleanup failed ({exc}). Check the device and resume cleanup with {hint}"
        pending = [
            item for item in result.execution_records if item.task_owned_remote and not item.terminal
        ]
        if pending:
            if any(not item.invocation_id for item in pending):
                return (
                    f"{result.task_id} has unknown execution without an invocation ID. "
                    "Verify device state before retiring the Runtime. Do not resubmit."
                )
            return f"Task cleanup still pending. Continue with {hint}"
        return None

    async def close(self) -> None:
        retired = list(self._retired_toolsets)
        self._retired_toolsets.clear()
        query_toolset = self._query_toolset
        initial_toolset = self.toolset
        self._query_toolset = None
        self.toolset = None
        self._owns_query_toolset = False
        if query_toolset is not None:
            await query_toolset.close()
        if initial_toolset is not None and initial_toolset is not query_toolset:
            await initial_toolset.close()
        for toolset in retired:
            if toolset is not query_toolset and toolset is not initial_toolset:
                await toolset.close()
        await self._close_forge_operations()
        if self._skill_toolset is not None:
            await self._skill_toolset.close()

    def context_text(self) -> str:
        installed, catalog_error = installed_skills_from_catalog(
            self._catalog, self.state_store
        )
        return build_forge_skill_context(
            ForgeSkillContext(
                skill_tool_names=self.management_tool_names,
                active_runtime=self._observed_runtime,
                bound_runtime=self._bound_runtime,
                query_tools=self._query_tools,
                installed_skills=installed,
                binding_conflict=self._binding_conflict,
                runtime_error=self._runtime_error,
                gateway_error=self._gateway_error,
                skill_tools_error=self._skill_tools_error,
                catalog_error=catalog_error,
                mutation_note=self.mutation_note,
                forge_task_tool_names=self.forge_task_tool_names,
                forge_tool_ids=self._forge_tool_ids,
                forge_task_error=self._forge_tools_error,
                forge_task_context=self._forge_task_context_text(),
                active_task=self._active_task_summary(),
            )
        )

    def _forge_task_context_text(self) -> str | None:
        operations = self._forge_operations
        if operations is None:
            return None
        context = getattr(operations, "context_text", None)
        return context if isinstance(context, str) and context else None

    def _active_task_summary(self) -> dict[str, Any] | None:
        operations = self._forge_operations
        if operations is None:
            return None
        try:
            task = operations.coordinator.store.active()
        except Exception:
            return None
        if task is None or task.origin_session_key != self._conversation_id:
            return None
        return {
            "task_id": task.task_id,
            "status": task.status.value,
            "description": task.task_description,
        }

    async def _live_runtime_binding_error(
        self,
    ) -> tuple[str, dict[str, Any]] | None:
        """Check the live provider immediately before a Query dispatch.

        The persisted state check catches completed replacements; this catches a
        provider whose active runtime changed while the model was streaming.
        """
        bound = self._bound_runtime
        if bound is None or self._runtime_provider is None:
            return None
        try:
            current = self._runtime_provider()
            if inspect.isawaitable(current):
                current = await current
        except Exception as error:
            return (
                f"Cannot verify the live Forge Skill runtime for "
                f"{getattr(bound, 'skill_name', 'unknown')!r}: {error}. "
                "Do not retry the Query.",
                {
                    "error": "runtime_binding_unverifiable",
                    "skill_name": getattr(bound, "skill_name", None),
                    "expected_runtime_instance_id": getattr(
                        bound, "runtime_instance_id", None
                    ),
                    "error_type": type(error).__name__,
                },
            )
        if current is None or not _same_runtime(bound, current):
            return (
                f"Forge Query tools were declared for runtime instance "
                f"{getattr(bound, 'runtime_instance_id', None)!r}, but the live "
                "runtime is now "
                f"{getattr(current, 'runtime_instance_id', None)!r}. The Host "
                "will not dispatch a stale declaration to a replacement runtime; "
                "wait for refreshed declarations or start a new conversation.",
                {
                    "error": "runtime_binding_changed",
                    "skill_name": getattr(current, "skill_name", None)
                    or getattr(bound, "skill_name", None),
                    "expected_runtime_instance_id": getattr(
                        bound, "runtime_instance_id", None
                    ),
                    "current_runtime_instance_id": getattr(
                        current, "runtime_instance_id", None
                    ),
                },
            )
        return None

    def _runtime_binding_error(self) -> tuple[str, dict[str, Any]] | None:
        if self._binding_conflict is not None:
            conflict = self._binding_conflict
            return (
                f"Cannot use Forge Query tools: "
                f"{conflict.get('message', 'the runtime binding changed')}. "
                "This conversation is bound to the old runtime instance; start a "
                "new conversation after confirming the active runtime.",
                conflict,
            )
        if self._bound_runtime is None or self.state_store is None:
            return None
        expected = self._bound_runtime.runtime_instance_id
        skill_name = self._bound_runtime.skill_name
        try:
            state = self.state_store.load(skill_name)
        except Exception as error:
            return (
                f"Cannot verify the Forge Skill runtime binding for {skill_name!r}: {error}. "
                "Start a new conversation after confirming the active runtime.",
                {
                    "error": "runtime_binding_unverifiable",
                    "skill_name": skill_name,
                    "expected_runtime_instance_id": expected,
                    "error_type": type(error).__name__,
                },
            )
        if state is None or state.status != "running":
            return (
                f"Forge Skill runtime {skill_name!r} is no longer running. "
                "Start a new conversation after confirming the active runtime.",
                {
                    "error": "runtime_binding_changed",
                    "skill_name": skill_name,
                    "expected_runtime_instance_id": expected,
                    "current_status": None if state is None else state.status,
                    "current_runtime_instance_id": (
                        None if state is None else state.runtime_instance_id
                    ),
                },
            )
        if state.runtime_instance_id != expected:
            return (
                f"Forge Skill runtime {skill_name!r} changed from {expected} to "
                f"{state.runtime_instance_id}. This conversation is bound to the old "
                "instance; start a new conversation instead of replaying the query.",
                {
                    "error": "runtime_binding_changed",
                    "skill_name": skill_name,
                    "expected_runtime_instance_id": expected,
                    "current_status": state.status,
                    "current_runtime_instance_id": state.runtime_instance_id,
                },
            )
        return None


def _same_runtime(left: RuntimeBinding, right: RuntimeBinding) -> bool:
    if (
        getattr(left, "skill_name", None) != getattr(right, "skill_name", None)
        or getattr(left, "runtime_instance_id", None)
        != getattr(right, "runtime_instance_id", None)
    ):
        return False
    left_url = getattr(left, "gateway_url", None)
    right_url = getattr(right, "gateway_url", None)
    if left_url is not None and right_url is not None and left_url != right_url:
        return False
    left_identity = getattr(left, "gateway_identity", None)
    right_identity = getattr(right, "gateway_identity", None)
    if (
        left_identity is not None
        and right_identity is not None
        and left_identity != right_identity
    ):
        return False
    return True


def _string_argument(arguments: dict[str, Any], name: str) -> str | None:
    value = arguments.get(name)
    return value if isinstance(value, str) and value else None


__all__ = [
    "AgentToolset",
    "ApprovalDecision",
    "ApprovalRequest",
    "MUTATING_SKILL_TOOLS",
    "RuntimeBinding",
    "RuntimeProvider",
    "ToolApproval",
    "ToolPolicy",
]
