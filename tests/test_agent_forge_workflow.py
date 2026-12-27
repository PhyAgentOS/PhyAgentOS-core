from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host import (
    PROTOCOL_VERSION,
    AgentHost,
    ApprovalDecision,
    ConversationStore,
    ModelConfig,
)
from PhyAgentOS.agent_host.protocol import validate_refresh_message
from PhyAgentOS.agent_host.worker import CoreTransport, SubprocessCoreTransport
from PhyAgentOS.forge.agent_operations import build_forge_agent_operations
from PhyAgentOS.forge.agent_task import AgentTaskStore
from PhyAgentOS.forge.agent_tools import ForgeToolResult
from PhyAgentOS.forge.tool_client import ForgeToolClient

SendHandler = Callable[["FakeTransport", dict[str, Any]], Awaitable[None]]

QUERY_SPEC = {
    "tool_id": "sim.get_robot_info",
    "endpoint_id": "sim.robot",
    "operation": "get_robot_info",
    "semantics": "query",
    "description": "Read the current robot model and joint count.",
    "input_schema": {
        "type": "object",
        "properties": {"detail": {"type": "boolean"}},
        "additionalProperties": False,
    },
}

ACTION_SPEC = {
    "tool_id": "sim.move_joint",
    "endpoint_id": "sim.robot",
    "operation": "move_joint",
    "semantics": "action",
    "description": "Move one simulated joint.",
    "input_schema": {
        "type": "object",
        "properties": {"delta": {"type": "number"}},
        "additionalProperties": False,
    },
}

SKILL_TOOLS = (
    "forge_skill_list",
    "forge_skill_search",
    "forge_skill_inspect",
    "forge_skill_read",
    "forge_skill_doctor",
    "forge_runtime_status",
    "forge_runtime_logs",
    "forge_skill_install",
    "forge_runtime_start",
    "forge_runtime_stop",
)


def _declaration(name: str, properties: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "description": f"Fake Skill tool {name}",
        "parameters": {
            "type": "object",
            "properties": properties or {},
            "additionalProperties": False,
        },
    }


class FakeSkillAgentTools:
    """Stand-in for PhyAgentOS.skill_runtime.agent_tools.SkillAgentTools."""

    def __init__(self, catalog: "FakeCatalog", provider: "FakeRuntimeProvider") -> None:
        self.catalog = catalog
        self.provider = provider
        self.calls: list[tuple[str, dict[str, Any], str]] = []
        self.closed = False
        self.installed: list[dict[str, Any]] = []

    def declarations(self) -> list[dict[str, Any]]:
        return [
            _declaration("forge_skill_list"),
            _declaration("forge_skill_search", {"query": {"type": "string"}}),
            _declaration("forge_skill_inspect", {"name": {"type": "string"}}),
            _declaration("forge_skill_read", {"name": {"type": "string"}}),
            _declaration(
                "forge_skill_doctor",
                {"name": {"type": "string"}, "profile": {"type": "string"}},
            ),
            _declaration("forge_runtime_status", {"name": {"type": "string"}}),
            _declaration(
                "forge_runtime_logs",
                {"name": {"type": "string"}, "lines": {"type": "integer"}},
            ),
            _declaration(
                "forge_skill_install",
                {
                    "name": {"type": "string"},
                    "version": {"type": "string"},
                    "with_nodes": {"type": "boolean"},
                },
            ),
            _declaration(
                "forge_runtime_start",
                {
                    "name": {"type": "string"},
                    "profile": {"type": "string"},
                },
            ),
            _declaration("forge_runtime_stop", {"name": {"type": "string"}}),
        ]

    def execute(
        self, name: str, arguments: dict[str, Any], *, caller_id: str
    ) -> ForgeToolResult:
        self.calls.append((name, dict(arguments), caller_id))
        if name == "forge_skill_list":
            return _text('{"installed": ["robot-control-sim"]}')
        if name == "forge_skill_search":
            return _text(f'{{"results": ["{arguments.get("query", "")}"]}}')
        if name == "forge_skill_inspect":
            return _text(f'{{"skill": "{arguments.get("name", "")}"}}')
        if name == "forge_skill_read":
            return _text("# Skill document")
        if name == "forge_skill_doctor":
            return _text('{"ok": true}')
        if name == "forge_runtime_status":
            return _text('{"status": "not started"}')
        if name == "forge_runtime_logs":
            return _text("log line")
        if name == "forge_skill_install":
            skill_name = str(arguments.get("name", ""))
            self.installed.append({"name": skill_name, "version": "1.0.0"})
            self.catalog.add(skill_name, "1.0.0")
            return _text(f"installed {skill_name}")
        if name == "forge_runtime_start":
            skill_name = str(arguments.get("name", ""))
            profile = str(arguments.get("profile", ""))
            runtime = self.provider.start(skill_name, profile)
            return ForgeToolResult(
                content=[{"type": "text", "text": f"started {skill_name}/{profile}"}],
                is_error=False,
                details={
                    "runtime_changed": True,
                    "skill_name": skill_name,
                    "runtime_instance_id": runtime.runtime_instance_id,
                },
            )
        if name == "forge_runtime_stop":
            skill_name = str(arguments.get("name", ""))
            self.provider.stop(skill_name)
            return ForgeToolResult(
                content=[{"type": "text", "text": f"stopped {skill_name}"}],
                is_error=False,
                details={"runtime_changed": True, "skill_name": skill_name},
            )
        return ForgeToolResult(
            content=[{"type": "text", "text": f"unknown fake Skill tool {name}"}],
            is_error=True,
            details={"error": "unknown_tool", "tool": name},
        )

    def close(self) -> None:
        self.closed = True


class AsyncFakeSkillAgentTools(FakeSkillAgentTools):
    async def execute(  # type: ignore[override]
        self, name: str, arguments: dict[str, Any], *, caller_id: str
    ) -> ForgeToolResult:
        return super().execute(name, arguments, caller_id=caller_id)


class FakeGateway:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.client = ForgeToolClient(
            "http://gateway.test",
            transport=httpx.MockTransport(self._handler),
        )

    def _handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/tools":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {
                        "tools": [QUERY_SPEC, ACTION_SPEC],
                        "gateway_identity": "gateway-test",
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/tools/sim.get_robot_info":
            return httpx.Response(200, json={"ok": True, "data": QUERY_SPEC})
        if (
            request.method == "GET"
            and request.url.path == "/tools/sim.get_robot_info/context"
        ):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {"ready": True, "binding_error": None},
                },
            )
        if request.method == "GET" and request.url.path == "/tools/sim.move_joint":
            return httpx.Response(200, json={"ok": True, "data": ACTION_SPEC})
        if (
            request.method == "GET"
            and request.url.path == "/tools/sim.move_joint/context"
        ):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {"ready": True, "binding_error": None},
                },
            )
        if (
            request.method == "POST"
            and request.url.path == "/tools/sim.move_joint:invoke"
        ):
            return httpx.Response(
                202,
                json={
                    "ok": True,
                    "data": {
                        "invocation_id": "inv-move-1",
                        "attempt_id": "attempt-move-1",
                    },
                },
            )
        if (
            request.method == "POST"
            and request.url.path == "/tools/sim.robot/get_robot_info:invoke"
        ):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {
                        "response": {
                            "outcome": "completed",
                            "result": {
                                "status": "succeeded",
                                "outputs": {"name": "piper", "dof": 7},
                            },
                        }
                    },
                },
            )
        return httpx.Response(404, json={"ok": False, "msg": "not found"})


class FakeStateStore:
    def __init__(self) -> None:
        self.states: dict[str, Any] = {}

    def load(self, name: str) -> Any | None:
        return self.states.get(name)


class FakeCatalog:
    def __init__(self) -> None:
        self.entries: dict[str, Any] = {}

    def add(
        self,
        name: str,
        version: str,
        tool_ids: tuple[str, ...] = ("sim.get_robot_info",),
    ) -> None:
        self.entries[name] = SimpleNamespace(
            name=name,
            version=version,
            profiles={"sim": object()},
            tools_for_profile=lambda profile, ids=tool_ids: tuple(ids),
        )

    def get(self, name: str) -> Any:
        try:
            return self.entries[name]
        except KeyError as error:
            raise KeyError(f"Skill {name!r} is not installed") from error

    def list(self) -> list[Any]:
        return list(self.entries.values())


class FakeRuntimeProvider:
    def __init__(self, state_store: FakeStateStore) -> None:
        self.state_store = state_store
        self.binding: Any | None = None
        self.next_instance = 0
        self.gateways: list[FakeGateway] = []
        self.history: list[Any] = []

    def current(self) -> Any | None:
        return self.binding

    def start(self, skill_name: str, profile: str) -> Any:
        self.next_instance += 1
        gateway = FakeGateway()
        binding = SimpleNamespace(
            skill_name=skill_name,
            skill_version="1.0.0",
            profile=profile,
            runtime_instance_id=f"runtime-{self.next_instance}",
            gateway_url="http://gateway.test",
            gateway_identity="gateway-test",
            client=gateway.client,
        )
        self.binding = binding
        self.state_store.states[skill_name] = SimpleNamespace(
            status="running",
            runtime_instance_id=binding.runtime_instance_id,
            profile=profile,
        )
        binding.gateway = gateway
        self.gateways.append(gateway)
        self.history.append(binding)
        return binding

    def stop(self, skill_name: str) -> None:
        self.binding = None
        self.state_store.states[skill_name] = SimpleNamespace(
            status="stopped",
            runtime_instance_id="runtime-stopped",
            profile="sim",
        )


class FakeTransport:
    def __init__(self, on_send: SendHandler) -> None:
        self.on_send = on_send
        self.sent: list[dict[str, Any]] = []
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.closed = False

    async def send(self, message: dict[str, Any]) -> None:
        self.sent.append(message)
        await self.on_send(self, message)

    async def receive(self) -> dict[str, Any] | None:
        return await self.queue.get()

    async def close(self) -> None:
        self.closed = True
        await self.queue.put(None)

    async def emit(self, message: dict[str, Any]) -> None:
        await self.queue.put(message)


class AllowApproval:
    def __init__(self) -> None:
        self.requests: list[Any] = []

    async def approve(self, request: Any) -> ApprovalDecision:
        self.requests.append(request)
        return ApprovalDecision(True, "allowed by test", approved_by="test")


class DenyApproval:
    async def approve(self, request: Any) -> ApprovalDecision:
        return ApprovalDecision(False, "denied by test", approved_by="test")


class RuntimeSwitchingApproval:
    """Approve after the registry has moved to a replacement runtime."""

    def __init__(self, provider: FakeRuntimeProvider) -> None:
        self.provider = provider
        self.requests: list[Any] = []

    async def approve(self, request: Any) -> ApprovalDecision:
        self.requests.append(request)
        self.provider.start("robot-control-sim", "sim")
        return ApprovalDecision(True, "approved during switch", approved_by="test")


def _text(text: str) -> ForgeToolResult:
    return ForgeToolResult(
        content=[{"type": "text", "text": text}],
        is_error=False,
        details={},
    )


def assistant_tool_call(
    tool_call_id: str, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [
            {"type": "toolCall", "id": tool_call_id, "name": name, "arguments": arguments}
        ],
        "stopReason": "toolUse",
        "timestamp": 10,
    }


def assistant_text(text: str) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "stopReason": "stop",
        "timestamp": 10,
    }


def opened_message(message: dict[str, Any]) -> dict[str, Any]:
    core_id = message.get("core_session_id") or f"core_{message['conversation_id']}"
    if message.get("core_session_id"):
        source = "existing"
    elif message.get("migration"):
        source = "migrated"
    else:
        source = "created"
    payload: dict[str, Any] = {
        "type": "opened",
        "conversation_id": message["conversation_id"],
        "core_session_id": core_id,
        "session_source": source,
    }
    if source == "migrated":
        migration = message["migration"]
        payload["migration"] = {
            "source": migration.get("source", "host_conversation_v1"),
            "version": migration.get("version", 1),
        }
    return payload


async def emit_display(
    transport: FakeTransport,
    run_id: str,
    message: dict[str, Any],
) -> None:
    text_parts = []
    tool_calls = []
    for block in message.get("content", []):
        if block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif block.get("type") == "toolCall":
            tool_calls.append(
                {
                    "id": block["id"],
                    "name": block["name"],
                    "arguments": block.get("arguments", {}),
                }
            )
    display: dict[str, Any] = {
        "type": "assistant_display",
        "run_id": run_id,
        "text": "".join(text_parts),
        "stopReason": message.get("stopReason", "stop"),
        "timestamp": message.get("timestamp", 10),
    }
    if tool_calls:
        display["toolCalls"] = tool_calls
    await transport.emit(display)


def make_host(
    tmp_path: Path,
    *,
    provider: FakeRuntimeProvider,
    skill_tools: FakeSkillAgentTools,
    approval: Any | None = None,
    transport_factory: Callable[[], Awaitable[CoreTransport]] | None = None,
    conversation_id: str | None = None,
    task_workspace: str | Path | None = None,
) -> AgentHost:
    store = ConversationStore(tmp_path)
    conversation = (
        store.create(conversation_id)
        if conversation_id is not None
        else store.create()
    )
    return AgentHost(
        conversation,
        store=store,
        model=ModelConfig(provider="fake", model="fake"),
        skill_tools=skill_tools,
        runtime_provider=provider.current,
        approval=approval,
        catalog=skill_tools.catalog,
        state_store=provider.state_store,
        transport_factory=transport_factory,
        task_workspace=task_workspace,
    )


def workflow_factory(
    provider: FakeRuntimeProvider,
    skill_tools: FakeSkillAgentTools,
    steps: list[tuple[str, dict[str, Any]]],
) -> tuple[Callable[[], Awaitable[CoreTransport]], list[FakeTransport], list[dict[str, Any]]]:
    transports: list[FakeTransport] = []
    last_result: list[dict[str, Any]] = []

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            validate_open_tools(message)
            await transport.emit(
                opened_message(message)
            )
            return
        if message["type"] == "refresh":
            validate_refresh_message(message)
            return
        if message["type"] == "prompt":
            await _emit_step(transport, message["run_id"], 0, steps)
            return
        if message["type"] == "tool_result":
            last_result.append(message)
            next_step = len(last_result)
            if next_step < len(steps):
                await _emit_step(transport, message["run_id"], next_step, steps)
                return
            await emit_display(
                transport,
                message["run_id"],
                assistant_text("The robot is a piper with 7 joints."),
            )
            await transport.emit(
                {
                    "type": "run_settled",
                    "run_id": message["run_id"],
                    "status": "completed",
                }
            )

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    return factory, transports, last_result


async def _emit_step(
    transport: FakeTransport,
    run_id: str,
    index: int,
    steps: list[tuple[str, dict[str, Any]]],
) -> None:
    name, arguments = steps[index]
    await _emit_call(transport, run_id, f"call-{index}", name, arguments)


async def _emit_call(
    transport: FakeTransport,
    run_id: str,
    tool_call_id: str,
    name: str,
    arguments: dict[str, Any],
) -> None:
    await emit_display(
        transport,
        run_id,
        assistant_tool_call(tool_call_id, name, arguments),
    )
    await transport.emit(
        {
            "type": "tool_call",
            "run_id": run_id,
            "tool_call_id": tool_call_id,
            "name": name,
            "arguments": arguments,
        }
    )


def validate_open_tools(message: dict[str, Any]) -> None:
    names = {declaration["name"] for declaration in message["tools"]}
    assert set(SKILL_TOOLS) <= names


async def test_no_runtime_skill_workflow_refreshes_query_declarations_and_context(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    skill_tools = FakeSkillAgentTools(catalog, provider)
    approval = AllowApproval()
    steps = [
        ("forge_skill_list", {}),
        ("forge_skill_search", {"query": "robot"}),
        ("forge_skill_install", {"name": "robot-control-sim"}),
        ("forge_runtime_start", {"name": "robot-control-sim", "profile": "sim"}),
        ("forge_query_sim_get_robot_info", {"detail": True}),
    ]
    factory, transports, _ = workflow_factory(provider, skill_tools, steps)
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=approval,
        transport_factory=factory,
    )
    try:
        result = await host.submit("prepare a simulation and read its robot")
    finally:
        await host.close()

    assert result.ok, result.error
    assert result.text == "The robot is a piper with 7 joints."
    assert [call[0] for call in skill_tools.calls] == [
        "forge_skill_list",
        "forge_skill_search",
        "forge_skill_install",
        "forge_runtime_start",
    ]
    assert all(
        call[2].startswith("paos:agent:") and ":run_" in call[2]
        for call in skill_tools.calls
    )
    assert [request.action for request in approval.requests] == ["install", "start"]

    sent = transports[0].sent
    open_message = sent[0]
    assert open_message["type"] == "open"
    assert "Skill runtime: none active" in open_message["system_context"]
    assert "Physical Action and Session tools are unsupported" in open_message[
        "system_context"
    ]
    assert "not that PAOS, Forge, or Skills do not exist" in open_message[
        "system_context"
    ]
    assert "Forge task tools: unavailable" in open_message["system_context"]
    assert "approval" in open_message["system_context"].lower()

    refreshes = [message for message in sent if message["type"] == "refresh"]
    assert refreshes
    assert any(
        any(
            declaration["name"] == "forge_query_sim_get_robot_info"
            for declaration in message["tools"]
        )
        for message in refreshes
    )
    query_result_index = next(
        index
        for index, message in enumerate(sent)
        if message["type"] == "tool_result"
        and message["tool_name"] == "forge_query_sim_get_robot_info"
    )
    assert any(
        message["type"] == "refresh"
        and any(
            declaration["name"] == "forge_query_sim_get_robot_info"
            for declaration in message["tools"]
        )
        for message in sent[:query_result_index]
    )
    query_refresh = next(
        message
        for message in sent[:query_result_index]
        if message["type"] == "refresh"
        and any(
            declaration["name"] == "forge_query_sim_get_robot_info"
            for declaration in message["tools"]
        )
    )
    assert "Declared Forge Query tools: forge_query_sim_get_robot_info" in query_refresh[
        "system_context"
    ]
    assert "robot-control-sim" in query_refresh["system_context"]
    assert "Physical Action and Session tools are unsupported" in query_refresh[
        "system_context"
    ]
    assert any(
        "Installed Skills: robot-control-sim 1.0.0" in message.get(
            "system_context", ""
        )
        for message in refreshes
    )

    query_result = next(
        message
        for message in sent
        if message["type"] == "tool_result"
        and message["tool_name"] == "forge_query_sim_get_robot_info"
    )
    assert query_result["is_error"] is False
    assert '"name": "piper"' in query_result["content"][0]["text"]
    assert provider.gateways and any(
        method == "POST" for method, _ in provider.gateways[0].requests
    )

    roles = [message["role"] for message in host.conversation.messages]
    assert roles == [
        "user",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
    ]


async def test_model_arguments_cannot_grant_approval_or_extra_permissions(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    skill_tools = FakeSkillAgentTools(catalog, provider)
    host = make_host(tmp_path, provider=provider, skill_tools=skill_tools)
    try:
        await host.tool_policy.refresh()
        no_channel = await host.tool_policy.execute(
            "forge_skill_install", {"name": "robot-control-sim"}, caller_id="paos:test"
        )
        assert no_channel.is_error is True
        assert no_channel.details["error"] == "host_approval_required"
        assert skill_tools.calls == []

        overreach = await host.tool_policy.execute(
            "forge_skill_install",
            {"name": "robot-control-sim", "approved": True},
            caller_id="paos:test",
        )
        assert overreach.is_error is True
        assert overreach.details["error"] == "invalid_arguments"
        assert "approved" in overreach.details["approval_fields"]
        assert skill_tools.calls == []
    finally:
        await host.close()

    denying = DenyApproval()
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=denying,
    )
    try:
        denied = await host.tool_policy.execute(
            "forge_runtime_start",
            {"name": "robot-control-sim", "profile": "sim"},
            caller_id="paos:test",
        )
        assert denied.is_error is True
        assert denied.details["error"] == "host_approval_denied"
        assert skill_tools.calls == []
    finally:
        await host.close()


async def test_async_skill_tool_provider_is_awaited(tmp_path: Path) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    skill_tools = AsyncFakeSkillAgentTools(catalog, provider)
    catalog.add("robot-control-sim", "1.0.0")
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
    )
    try:
        await host.tool_policy.refresh()
        result = await host.tool_policy.execute(
            "forge_skill_list", {}, caller_id="paos:test"
        )
        assert result.is_error is False
        assert "robot-control-sim" in result.content[0]["text"]
    finally:
        await host.close()


async def test_external_runtime_switch_keeps_old_binding_and_blocks_query(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    skill_tools = FakeSkillAgentTools(catalog, provider)
    provider.start("robot-control-sim", "sim")
    old_gateway = provider.gateways[-1]
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
    )
    try:
        await host.tool_policy.refresh()
        assert any(
            tool.name == "forge_query_sim_get_robot_info" for tool in host.tools
        )

        new_binding = SimpleNamespace(
            skill_name="robot-control-sim",
            skill_version="2.0.0",
            profile="sim",
            runtime_instance_id="runtime-new",
            gateway_url="http://gateway-new.test",
            gateway_identity="gateway-new",
            client=ForgeToolClient(
                "http://gateway-new.test",
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(
                        200, json={"ok": True, "data": {"tools": [QUERY_SPEC]}}
                    )
                ),
            ),
            gateway=FakeGateway(),
        )
        provider.binding = new_binding
        state_store.states["robot-control-sim"] = SimpleNamespace(
            status="running",
            runtime_instance_id="runtime-new",
            profile="sim",
        )

        await host.tool_policy.refresh()
        assert "Runtime binding conflict" in host.tool_policy.context_text()
        assert "runtime-new" in host.tool_policy.context_text()
        result = await host.tool_policy.execute(
            "forge_query_sim_get_robot_info", {}, caller_id="paos:test"
        )
        assert result.is_error is True
        assert result.details["error"] == "runtime_binding_changed"
        assert "bound to the old runtime" in result.content[0]["text"]
        assert not any(
            method == "POST" for method, _ in old_gateway.requests
        )
    finally:
        await host.close()


async def test_lifecycle_change_blocks_a_stale_query_before_refresh(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    catalog.add("robot-control-sim", "1.0.0", tool_ids=("sim.get_robot_info",))
    skill_tools = FakeSkillAgentTools(catalog, provider)
    provider.start("robot-control-sim", "sim")
    gateway = provider.gateways[-1]
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
        task_workspace=tmp_path / "task_workspace",
    )
    try:
        await host.tool_policy.refresh()
        assert any(
            tool.name == "forge_query_sim_get_robot_info" for tool in host.tools
        )
        assert "forge_task_create" in {
            declaration["name"]
            for declaration in host.tool_policy.declarations
        }

        stopped = await host.tool_policy.execute(
            "forge_runtime_stop",
            {"name": "robot-control-sim"},
            caller_id="paos:test",
        )
        assert stopped.is_error is False
        assert stopped.details["runtime_changed"] is True

        stale = await host.tool_policy.execute(
            "forge_query_sim_get_robot_info", {}, caller_id="paos:test"
        )
        assert stale.is_error is True
        assert stale.details["error"] == "stale_query_declaration"
        stale_task = await host.tool_policy.execute(
            "forge_task_create",
            {"task_description": "Use the old runtime"},
            caller_id="paos:test",
        )
        assert stale_task.is_error is True
        assert stale_task.details["error"] == "stale_forge_declaration"
        assert not any(method == "POST" for method, _ in gateway.requests)

        await host.tool_policy.refresh(allow_rebind=True)
        assert "Skill runtime: none active" in host.tool_policy.context_text()
        after_refresh = await host.tool_policy.execute(
            "forge_query_sim_get_robot_info", {}, caller_id="paos:test"
        )
        assert after_refresh.is_error is True
        assert after_refresh.details["error"] == "tool_not_available"
        after_refresh_task = await host.tool_policy.execute(
            "forge_task_create",
            {"task_description": "No runtime"},
            caller_id="paos:test",
        )
        assert after_refresh_task.is_error is True
        assert after_refresh_task.details["error"] == "tool_not_available"
    finally:
        await host.close()


def test_default_prompt_explains_paos_forge_and_skills() -> None:
    from PhyAgentOS.agent_host.config import DEFAULT_SYSTEM_PROMPT

    lowered = DEFAULT_SYSTEM_PROMPT.lower()
    assert "phyagentos" in lowered
    assert "forge" in lowered
    assert "skill" in lowered
    assert "not that paos, forge, or skills do not exist" in lowered
    assert "unavailable rather than denying the product" in lowered


def test_forge_context_states_the_action_session_gap_without_denying_the_product() -> None:
    from PhyAgentOS.agent_host.forge_context import (
        ForgeSkillContext,
        build_forge_skill_context,
    )

    context = build_forge_skill_context(ForgeSkillContext())
    assert "not that PAOS, Forge, or Skills do not exist" in context
    assert "Physical Action and Session tools are unsupported" in context
    assert "Forge task tools: unavailable" in context


def test_real_skill_agent_tools_exposes_the_agreed_stable_names() -> None:
    from PhyAgentOS.skill_runtime.agent_tools import SkillAgentTools

    provider = SkillAgentTools()
    names = {
        declaration["name"]
        for declaration in provider.declarations()
        if isinstance(declaration, dict)
    }
    assert set(SKILL_TOOLS) <= names


async def test_live_runtime_replacement_is_rejected_before_state_reconciles(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    skill_tools = FakeSkillAgentTools(catalog, provider)
    provider.start("robot-control-sim", "sim")
    gateway = provider.gateways[-1]
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
    )
    replacement_client = ForgeToolClient(
        "http://replacement.test",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"ok": True, "data": {"tools": [QUERY_SPEC]}}
            )
        ),
    )
    try:
        await host.tool_policy.refresh()
        provider.binding = SimpleNamespace(
            skill_name="robot-control-sim",
            skill_version="2.0.0",
            profile="sim",
            runtime_instance_id="runtime-replacement",
            gateway_url="http://replacement.test",
            gateway_identity="gateway-replacement",
            client=replacement_client,
        )
        # The persisted state still names the old instance, so only the live
        # provider check can catch the replacement here.
        result = await host.tool_policy.execute(
            "forge_query_sim_get_robot_info", {}, caller_id="paos:test"
        )
        assert result.is_error is True
        assert result.details["error"] == "runtime_binding_changed"
        assert result.details["current_runtime_instance_id"] == "runtime-replacement"
        assert not any(method == "POST" for method, _ in gateway.requests)
    finally:
        await host.close()
        await replacement_client.close()


def _refresh_before(sent: list[dict[str, Any]], index: int) -> dict[str, Any]:
    for message in reversed(sent[:index]):
        if message["type"] == "refresh":
            return message
    raise AssertionError("no refresh before the tool result")


def _declaration_names(message: dict[str, Any]) -> set[str]:
    return {declaration["name"] for declaration in message["tools"]}


async def test_task_bound_forge_tools_persist_and_survive_stop_start(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    catalog.add("robot-control-sim", "1.0.0", tool_ids=("sim.get_robot_info",))
    skill_tools = FakeSkillAgentTools(catalog, provider)
    workspace = tmp_path / "agent_workspace"
    transports: list[FakeTransport] = []
    results: list[dict[str, Any]] = []
    task_id_holder: dict[str, str] = {}
    starts = 0
    calls = 0

    async def on_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        nonlocal starts, calls
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
            return
        if message["type"] == "refresh":
            validate_refresh_message(message)
            return
        if message["type"] == "prompt":
            calls += 1
            await _emit_call(
                transport,
                message["run_id"],
                f"call-{calls}",
                "forge_runtime_start",
                {"name": "robot-control-sim", "profile": "sim"},
            )
            return
        if message["type"] != "tool_result":
            return
        results.append(message)
        name = message["tool_name"]
        run_id = message["run_id"]
        if name == "forge_runtime_start":
            starts += 1
            if starts == 1:
                calls += 1
                await _emit_call(
                    transport,
                    run_id,
                    f"call-{calls}",
                    "forge_task_create",
                    {"task_description": "Read the simulation robot"},
                )
            else:
                await emit_display(
                    transport,
                    run_id,
                    assistant_text("Task workflow complete."),
                )
                await transport.emit(
                    {"type": "run_settled", "run_id": run_id, "status": "completed"}
                )
            return
        if name == "forge_task_create":
            task_id_holder["task_id"] = message["details"]["task"]["task_id"]
            calls += 1
            await _emit_call(
                transport,
                run_id,
                f"call-{calls}",
                "forge_tool_query",
                {
                    "task_id": task_id_holder["task_id"],
                    "tool_id": "sim.get_robot_info",
                    "arguments": {"detail": True},
                },
            )
            return
        if name == "forge_tool_query":
            calls += 1
            await _emit_call(
                transport,
                run_id,
                f"call-{calls}",
                "forge_task_get",
                {"task_id": task_id_holder["task_id"]},
            )
            return
        if name == "forge_task_get":
            calls += 1
            await _emit_call(
                transport,
                run_id,
                f"call-{calls}",
                "forge_task_finalize",
                {"task_id": task_id_holder["task_id"]},
            )
            return
        if name == "forge_task_finalize":
            calls += 1
            await _emit_call(
                transport,
                run_id,
                f"call-{calls}",
                "forge_runtime_stop",
                {"name": "robot-control-sim"},
            )
            return
        if name == "forge_runtime_stop":
            calls += 1
            await _emit_call(
                transport,
                run_id,
                f"call-{calls}",
                "forge_runtime_start",
                {"name": "robot-control-sim", "profile": "sim"},
            )
            return

    async def factory() -> CoreTransport:
        transport = FakeTransport(on_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        transports.append(transport)
        return transport

    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
        transport_factory=factory,
        conversation_id="conv-task",
        task_workspace=workspace,
    )
    try:
        result = await host.submit("create a task, query, finalize, then restart")
    finally:
        await host.close()

    assert result.ok, result.error
    assert result.text == "Task workflow complete."
    task_id = task_id_holder["task_id"]
    by_name: dict[str, list[dict[str, Any]]] = {}
    for message in results:
        by_name.setdefault(message["tool_name"], []).append(message)

    create = by_name["forge_task_create"][0]
    assert create["details"]["task"]["origin_session_key"] == "conv-task"
    query = by_name["forge_tool_query"][0]
    assert query["is_error"] is False
    assert query["details"]["execution"]["status"] == "succeeded"
    assert "piper" in query["content"][0]["text"]
    task_get = by_name["forge_task_get"][0]
    assert task_get["details"]["task"]["status"] == "executing"
    finalized = by_name["forge_task_finalize"][0]
    assert finalized["details"]["task"]["status"] == "succeeded"
    assert by_name["forge_runtime_stop"][0]["details"]["runtime_changed"] is True

    sent = transports[0].sent
    refreshes = [message for message in sent if message["type"] == "refresh"]
    assert any(
        "forge_task_create" in _declaration_names(message) for message in refreshes
    )
    assert any(
        "Forge task tools:" in message.get("system_context", "")
        and "AgentTask workflow" in message.get("system_context", "")
        for message in refreshes
    )
    assert any(
        "forge_tool_start_action" in _declaration_names(message)
        and "Physical Action/Session start tools are declared"
        in message.get("system_context", "")
        for message in refreshes
    )
    assert any(
        "Physical Action and Session are available only through a frozen "
        "AgentTask binding" in message.get("system_context", "")
        for message in refreshes
    )
    assert any(
        "Forge task context:" in message.get("system_context", "")
        and "conv-task" in message.get("system_context", "")
        for message in refreshes
    )

    stop_result_index = next(
        index
        for index, message in enumerate(sent)
        if message["type"] == "tool_result"
        and message["tool_name"] == "forge_runtime_stop"
    )
    stop_refresh = _refresh_before(sent, stop_result_index)
    assert "forge_task_create" not in _declaration_names(stop_refresh)
    assert "Forge task tools: unavailable" in stop_refresh["system_context"]
    assert "Physical Action and Session tools are unsupported" in stop_refresh[
        "system_context"
    ]

    start_result_indexes = [
        index
        for index, message in enumerate(sent)
        if message["type"] == "tool_result"
        and message["tool_name"] == "forge_runtime_start"
    ]
    assert len(start_result_indexes) == 2
    restarted_refresh = _refresh_before(sent, start_result_indexes[1])
    assert "forge_task_create" in _declaration_names(restarted_refresh)
    assert "Forge task tools:" in restarted_refresh["system_context"]

    persisted = AgentTaskStore(workspace).get(task_id)
    assert persisted.status.value == "succeeded"

    first_runtime = provider.history[0]
    fresh_gateway = FakeGateway()
    runtime_copy = SimpleNamespace(
        skill_name=first_runtime.skill_name,
        skill_version=first_runtime.skill_version,
        profile=first_runtime.profile,
        runtime_instance_id=first_runtime.runtime_instance_id,
        gateway_url=first_runtime.gateway_url,
        gateway_identity=first_runtime.gateway_identity,
        client=fresh_gateway.client,
    )
    operations = build_forge_agent_operations(
        workspace=workspace,
        runtime=runtime_copy,
        tool_ids=("sim.get_robot_info",),
        origin_session_key="conv-task",
    )
    try:
        report = await operations.reconcile()
        assert not report.unresolved
        assert operations.coordinator.get_task(task_id).status.value == "succeeded"
    finally:
        await operations.close()


async def test_other_conversation_cannot_read_or_finalize_a_task(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    catalog.add("robot-control-sim", "1.0.0", tool_ids=("sim.get_robot_info",))
    skill_tools = FakeSkillAgentTools(catalog, provider)
    workspace = tmp_path / "agent_workspace"

    first_task_id: dict[str, str] = {}

    async def owner_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
            return
        if message["type"] == "refresh":
            return
        if message["type"] == "prompt":
            await _emit_call(
                transport,
                message["run_id"],
                "owner-1",
                "forge_runtime_start",
                {"name": "robot-control-sim", "profile": "sim"},
            )
            return
        if message["type"] == "tool_result":
            if message["tool_name"] == "forge_runtime_start":
                await _emit_call(
                    transport,
                    message["run_id"],
                    "owner-2",
                    "forge_task_create",
                    {"task_description": "Owner task"},
                )
            elif message["tool_name"] == "forge_task_create":
                first_task_id["id"] = message["details"]["task"]["task_id"]
                await _emit_call(
                    transport,
                    message["run_id"],
                    "owner-3",
                    "forge_tool_query",
                    {
                        "task_id": first_task_id["id"],
                        "tool_id": "sim.get_robot_info",
                        "arguments": {},
                    },
                )
            elif message["tool_name"] == "forge_tool_query":
                await _emit_call(
                    transport,
                    message["run_id"],
                    "owner-4",
                    "forge_task_finalize",
                    {"task_id": first_task_id["id"]},
                )
            elif message["tool_name"] == "forge_task_finalize":
                await emit_display(
                    transport,
                    message["run_id"],
                    assistant_text("owner done"),
                )
                await transport.emit(
                    {
                        "type": "run_settled",
                        "run_id": message["run_id"],
                        "status": "completed",
                    }
                )

    async def owner_factory() -> CoreTransport:
        transport = FakeTransport(owner_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    owner = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
        transport_factory=owner_factory,
        conversation_id="conv-owner",
        task_workspace=workspace,
    )
    try:
        owner_result = await owner.submit("own the task")
    finally:
        await owner.close()
    assert owner_result.ok, owner_result.error
    task_id = first_task_id["id"]

    other_results: list[dict[str, Any]] = []
    gateway = provider.gateways[-1]
    posts_before_other = [
        request for request in gateway.requests if request[0] == "POST"
    ]

    async def other_send(transport: FakeTransport, message: dict[str, Any]) -> None:
        if message["type"] == "open":
            await transport.emit(
                opened_message(message)
            )
            return
        if message["type"] == "refresh":
            return
        if message["type"] == "prompt":
            await _emit_call(
                transport,
                message["run_id"],
                "other-1",
                "forge_task_get",
                {"task_id": task_id},
            )
            return
        if message["type"] == "tool_result":
            other_results.append(message)
            if message["tool_name"] == "forge_task_get":
                await _emit_call(
                    transport,
                    message["run_id"],
                    "other-2",
                    "forge_task_finalize",
                    {"task_id": task_id},
                )
            elif message["tool_name"] == "forge_task_finalize":
                await _emit_call(
                    transport,
                    message["run_id"],
                    "other-3",
                    "forge_tool_query",
                    {
                        "task_id": task_id,
                        "tool_id": "sim.get_robot_info",
                        "arguments": {},
                    },
                )
            elif message["tool_name"] == "forge_tool_query":
                await emit_display(
                    transport,
                    message["run_id"],
                    assistant_text("other done"),
                )
                await transport.emit(
                    {
                        "type": "run_settled",
                        "run_id": message["run_id"],
                        "status": "completed",
                    }
                )

    async def other_factory() -> CoreTransport:
        transport = FakeTransport(other_send)
        await transport.emit({"type": "ready", "protocol_version": PROTOCOL_VERSION})
        return transport

    other = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=AllowApproval(),
        transport_factory=other_factory,
        conversation_id="conv-other",
        task_workspace=workspace,
    )
    try:
        other_result = await other.submit("steal the task")
    finally:
        await other.close()

    assert other_result.ok, other_result.error
    assert [message["tool_name"] for message in other_results] == [
        "forge_task_get",
        "forge_task_finalize",
        "forge_tool_query",
    ]
    for message in other_results:
        assert message["is_error"] is True
        assert message["details"]["error"] == "task_not_available"
        assert "Owner task" not in message["content"][0]["text"]
        assert task_id not in message["content"][0]["text"]
    assert [
        request for request in gateway.requests if request[0] == "POST"
    ] == posts_before_other
    assert AgentTaskStore(workspace).get(task_id).status.value == "succeeded"


async def test_task_bound_action_is_not_exposed_without_host_approval(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    catalog.add("robot-control-sim", "1.0.0", tool_ids=("sim.get_robot_info",))
    skill_tools = FakeSkillAgentTools(catalog, provider)
    provider.start("robot-control-sim", "sim")
    gateway = provider.gateways[-1]
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=None,
        conversation_id="conv-action",
        task_workspace=tmp_path / "task_workspace",
    )
    try:
        await host.tool_policy.refresh()
        declared = {
            declaration["name"] for declaration in host.tool_policy.declarations
        }
        assert "forge_tool_start_action" not in declared
        assert "forge_tool_start_session" not in declared
        assert (
            "Physical Action/Session start tools are not declared"
            in host.tool_policy.context_text()
        )
        created = await host.tool_policy.execute(
            "forge_task_create",
            {"task_description": "Move the robot"},
            caller_id="paos:test",
        )
        assert created.is_error is False
        task_id = created.details["task"]["task_id"]
        blocked = await host.tool_policy.execute(
            "forge_tool_start_action",
            {
                "task_id": task_id,
                "tool_id": "sim.get_robot_info",
                "arguments": {},
            },
            caller_id="paos:test",
        )
        assert blocked.is_error is True
        assert blocked.details["error"] == "tool_not_available"
        assert not any(
            method == "POST" for method, _ in gateway.requests
        )
    finally:
        await host.close()


async def test_task_bound_action_uses_the_forge_approval_hook_once(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    catalog.add(
        "robot-control-sim",
        "1.0.0",
        tool_ids=("sim.get_robot_info", "sim.move_joint"),
    )
    skill_tools = FakeSkillAgentTools(catalog, provider)
    provider.start("robot-control-sim", "sim")
    gateway = provider.gateways[-1]
    approval = AllowApproval()
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=approval,
        conversation_id="conv-move",
        task_workspace=tmp_path / "task_workspace",
    )
    try:
        await host.tool_policy.refresh()
        declared = {
            declaration["name"] for declaration in host.tool_policy.declarations
        }
        assert "forge_tool_start_action" in declared
        assert (
            "Physical Action/Session start tools are declared"
            in host.tool_policy.context_text()
        )
        created = await host.tool_policy.execute(
            "forge_task_create",
            {"task_description": "Move the simulated joint"},
            caller_id="paos:test",
        )
        assert created.is_error is False, created.content
        task_id = created.details["task"]["task_id"]
        result = await host.tool_policy.execute(
            "forge_tool_start_action",
            {
                "task_id": task_id,
                "tool_id": "sim.move_joint",
                "arguments": {"delta": 0.1},
            },
            caller_id="paos:test",
        )
        assert result.is_error is False, result.content
        assert result.details["status"] == "accepted"
        assert result.details["invocation_id"] == "inv-move-1"
        assert [request.action for request in approval.requests] == ["start_action"]
        assert any(
            method == "POST"
            and path == "/tools/sim.move_joint:invoke"
            for method, path in gateway.requests
        )
    finally:
        await host.close()


async def test_forge_approval_rechecks_runtime_identity_after_terminal_decision(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    catalog.add(
        "robot-control-sim",
        "1.0.0",
        tool_ids=("sim.get_robot_info", "sim.move_joint"),
    )
    skill_tools = FakeSkillAgentTools(catalog, provider)
    provider.start("robot-control-sim", "sim")
    first_gateway = provider.gateways[-1]
    approval = RuntimeSwitchingApproval(provider)
    host = make_host(
        tmp_path,
        provider=provider,
        skill_tools=skill_tools,
        approval=approval,
        conversation_id="conv-switch-approval",
        task_workspace=tmp_path / "task_workspace",
    )
    try:
        await host.tool_policy.refresh()
        created = await host.tool_policy.execute(
            "forge_task_create",
            {"task_description": "Move before switch"},
            caller_id="paos:test",
        )
        assert created.is_error is False, created.content
        task_id = created.details["task"]["task_id"]
        result = await host.tool_policy.execute(
            "forge_tool_start_action",
            {
                "task_id": task_id,
                "tool_id": "sim.move_joint",
                "arguments": {"delta": 0.2},
            },
            caller_id="paos:test",
        )
        assert result.is_error is True
        assert result.details["error"] == "approval_denied"
        assert "runtime changed while approval was pending" in result.content[0]["text"]
        assert len(approval.requests) == 1
        assert not any(
            method == "POST" for method, _ in first_gateway.requests
        )
        assert provider.binding is not None
    finally:
        await host.close()


NODE = shutil.which("node")
WORKER = (
    Path(__file__).parents[1]
    / "PhyAgentOS"
    / "agent_core"
    / "dist"
    / "worker.mjs"
)
requires_core = pytest.mark.skipif(
    NODE is None or not WORKER.is_file(),
    reason="agent_core is not built or Node.js is unavailable",
)


@requires_core
async def test_real_core_round_trips_tool_results_and_uses_refreshed_declaration(
    tmp_path: Path,
) -> None:
    state_store = FakeStateStore()
    provider = FakeRuntimeProvider(state_store)
    catalog = FakeCatalog()
    skill_tools = FakeSkillAgentTools(catalog, provider)
    approval = AllowApproval()
    model = ModelConfig(
        provider="fake",
        model="fake",
        fake_responses=(
            {
                "toolCalls": [
                    {"id": "c1", "name": "forge_skill_list", "arguments": {}}
                ]
            },
            {
                "toolCalls": [
                    {
                        "id": "c2",
                        "name": "forge_skill_install",
                        "arguments": {"name": "robot-control-sim"},
                    }
                ]
            },
            {
                "toolCalls": [
                    {
                        "id": "c3",
                        "name": "forge_runtime_start",
                        "arguments": {
                            "name": "robot-control-sim",
                            "profile": "sim",
                        },
                    }
                ]
            },
            {
                "toolCalls": [
                    {
                        "id": "c4",
                        "name": "forge_query_sim_get_robot_info",
                        "arguments": {"detail": True},
                    }
                ]
            },
            {"text": "The robot is a piper with 7 joints."},
        ),
    )
    store = ConversationStore(tmp_path)

    async def factory() -> SubprocessCoreTransport:
        return await SubprocessCoreTransport.start([NODE or "node", str(WORKER)])

    host = await AgentHost.create(
        store=store,
        conversation_id="workflow",
        model=model,
        skill_tools=skill_tools,
        runtime_provider=provider.current,
        approval=approval,
        catalog=catalog,
        state_store=state_store,
        transport_factory=factory,
    )
    try:
        assert host.core_pid is not None
        result = await host.submit("install, start, then query the robot")
    finally:
        await host.close()

    assert result.ok, result.error
    assert result.text == "The robot is a piper with 7 joints."
    assert [call[0] for call in skill_tools.calls] == [
        "forge_skill_list",
        "forge_skill_install",
        "forge_runtime_start",
    ]
    assert [request.action for request in approval.requests] == ["install", "start"]
    gateway = provider.gateways[-1]
    assert any(
        method == "POST" and path == "/tools/sim.robot/get_robot_info:invoke"
        for method, path in gateway.requests
    )
    saved = store.load("workflow")
    roles = [message["role"] for message in saved.messages]
    assert roles == [
        "user",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
        "toolResult",
        "assistant",
    ]
    query_result = next(
        message for message in saved.messages if message["role"] == "toolResult"
        and message["toolName"] == "forge_query_sim_get_robot_info"
    )
    assert query_result["isError"] is False
    assert "piper" in query_result["content"][0]["text"]
