from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.forge.agent_operations import build_forge_agent_operations
from PhyAgentOS.forge.agent_task import (
    AgentTaskError,
    AgentTaskOutcome,
    AgentTaskStatus,
    AgentTaskStore,
    ToolExecutionRecord,
    tool_status_from_response,
)
from PhyAgentOS.forge.task_recovery import reconcile_runtime_references
from PhyAgentOS.forge.tool_binding import (
    ForgeSkillBindingError,
    ForgeSkillBindingResolver,
)
from PhyAgentOS.forge.tool_client import ForgeToolClient
from PhyAgentOS.skill_runtime.state import RuntimeState, RuntimeStateStore


def _query_spec() -> dict[str, Any]:
    return {
        "tool_id": "demo.query",
        "endpoint_id": "demo.query_endpoint",
        "operation": "read",
        "semantics": "query",
        "description": "Read demo state.",
        "input_schema": {
            "type": "object",
            "properties": {"detail": {"type": "boolean"}},
            "additionalProperties": False,
        },
    }


def _action_spec(tool_id: str = "demo.action") -> dict[str, Any]:
    return {
        "tool_id": tool_id,
        "endpoint_id": "demo.action_endpoint",
        "operation": "move",
        "semantics": "action",
        "description": "Move the demo robot.",
        "input_schema": {"type": "object", "properties": {}},
    }


def _session_spec() -> dict[str, Any]:
    return {
        "tool_id": "demo.session",
        "endpoint_id": "demo.session_endpoint",
        "operation": "stream",
        "semantics": "session",
        "description": "Stream demo state.",
        "input_schema": {"type": "object", "properties": {}},
    }


def _ok(data: dict[str, Any], status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"ok": True, "data": data})


class MockGateway:
    """Small in-memory Gateway contract; no hardware and no real network."""

    def __init__(self) -> None:
        self.identity = "gw_test"
        self.specs = {
            "demo.query": _query_spec(),
            "demo.action": _action_spec(),
            "demo.session": _session_spec(),
        }
        self.context_ready = {
            "demo.query": True,
            "demo.action": True,
            "demo.session": True,
        }
        self.action_behavior = "accept"
        self.invoke_timeout_limit: int | None = None
        self.action_complete_after_status_polls: int | None = None
        self.action_completion_result: dict[str, Any] = {
            "status": "succeeded",
            "outputs": {"moved": True},
        }
        self.action_status_polls: dict[str, int] = {}
        self.invocations: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []
        self._next = 0

    def client(self) -> ForgeToolClient:
        return ForgeToolClient(
            "http://gateway.test",
            transport=httpx.MockTransport(self.handler),
        )

    def _invocation(self, semantics: str) -> str:
        self._next += 1
        invocation_id = f"inv_{semantics}_{self._next}"
        self.invocations[invocation_id] = {
            "semantics": semantics,
            "phase": "accepted",
            "result": None,
        }
        return invocation_id

    def handler(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content) if request.content else None
        path = request.url.path
        self.requests.append((request.method, path, payload))
        if request.method == "GET" and path == "/tools":
            return _ok(
                {
                    "gateway_identity": self.identity,
                    "tools": list(self.specs.values()),
                }
            )
        if request.method == "GET" and path.startswith("/tools/"):
            if path.endswith("/context"):
                tool_id = path[len("/tools/") : -len("/context")]
                if tool_id not in self.specs:
                    return httpx.Response(404, json={"ok": False, "msg": "unknown tool"})
                ready = self.context_ready.get(tool_id, True)
                return _ok(
                    {
                        "tool_id": tool_id,
                        "ready": ready,
                        "binding_error": None if ready else "not bound",
                    }
                )
            tool_id = path[len("/tools/") :]
            spec = self.specs.get(tool_id)
            if spec is None:
                return httpx.Response(404, json={"ok": False, "msg": "unknown tool"})
            return _ok(spec)
        if (
            request.method == "POST"
            and path.endswith(":invoke")
            and self.invoke_timeout_limit is not None
            and payload.get("timeout_ms", 0) > self.invoke_timeout_limit
        ):
            # Gateway 1.1.4 rejects the top-level deadline before assigning an ID.
            message = (
                "timeout_ms must not exceed configured tools.invoke_timeout_ms "
                f"maximum {self.invoke_timeout_limit}"
            )
            return httpx.Response(400, json={"ok": False, "error": {"message": message}})
        if request.method == "POST" and path == "/tools/demo.query_endpoint/read:invoke":
            return _ok(
                {
                    "response": {
                        "outcome": "completed",
                        "result": {
                            "status": "succeeded",
                            "outputs": {"name": "piper", "dof": 7},
                        },
                    }
                }
            )
        if request.method == "POST" and path == "/tools/demo.action:invoke":
            if self.action_behavior == "transport_error":
                raise httpx.ConnectError("connection failed", request=request)
            if self.action_behavior == "timeout":
                raise httpx.ReadTimeout("no action reply", request=request)
            if self.action_behavior == "pre_dispatch_rejection":
                return httpx.Response(
                    503,
                    json={
                        "ok": False,
                        "error": {
                            "code": "FORGE_TOOL_ENDPOINT_UNAVAILABLE",
                            "message": "endpoint unavailable",
                            "retryable": True,
                        },
                    },
                )
            invocation_id = self._invocation("action")
            if self.action_behavior == "running":
                self.invocations[invocation_id]["phase"] = "running"
            if self.action_behavior == "lost_response":
                return httpx.Response(
                    504,
                    json={
                        "ok": False,
                        "error": {
                            "code": "FORGE_TOOL_INVOKE_TIMEOUT",
                            "message": "response lost after admission",
                            "retryable": False,
                        },
                        "data": {
                            "invocation_id": invocation_id,
                            "attempt_id": f"attempt_{invocation_id}",
                        },
                    },
                )
            return _ok(
                {
                    "invocation_id": invocation_id,
                    "attempt_id": f"attempt_{invocation_id}",
                },
                status=202,
            )
        if request.method == "POST" and path == "/tools/demo.session:invoke":
            invocation_id = self._invocation("session")
            return _ok(
                {
                    "invocation_id": invocation_id,
                    "attempt_id": f"attempt_{invocation_id}",
                },
                status=202,
            )
        if path.startswith("/invocations/"):
            parts = path[len("/invocations/") :].split("/")
            invocation_id = parts[0]
            invocation = self.invocations.get(invocation_id)
            if invocation is None:
                return httpx.Response(404, json={"ok": False, "msg": "unknown invocation"})
            if request.method == "POST" and len(parts) == 2 and parts[1] == "cancel":
                return _ok(
                    {
                        "invocation_id": invocation_id,
                        "cancel_status": "requested",
                        "terminal_proven": False,
                    },
                    status=202,
                )
            if request.method == "POST" and len(parts) == 2 and parts[1] == "stop":
                return _ok(
                    {
                        "invocation_id": invocation_id,
                        "status": "requested",
                        "terminal_proven": False,
                    },
                    status=202,
                )
            if request.method == "GET" and len(parts) == 1:
                if (
                    invocation["semantics"] == "action"
                    and self.action_complete_after_status_polls is not None
                ):
                    count = self.action_status_polls.get(invocation_id, 0) + 1
                    self.action_status_polls[invocation_id] = count
                    if count >= self.action_complete_after_status_polls:
                        invocation["phase"] = "completed"
                        invocation["result"] = dict(self.action_completion_result)
                return _ok(
                    {
                        "invocation_id": invocation_id,
                        "phase": invocation["phase"],
                    }
                )
            if request.method == "GET" and len(parts) == 2 and parts[1] == "result":
                if invocation["result"] is None:
                    return _ok(
                        {
                            "invocation_id": invocation_id,
                            "status": "pending",
                        },
                        status=202,
                    )
                return _ok(
                    {
                        "invocation_id": invocation_id,
                        "status": "available",
                        "result": invocation["result"],
                    }
                )
        return httpx.Response(404, json={"ok": False, "msg": f"unhandled {path}"})


def _runtime(client: ForgeToolClient) -> SimpleNamespace:
    return SimpleNamespace(
        skill_name="demo-skill",
        skill_version="1.0.0",
        profile="sim",
        runtime_instance_id="runtime_test",
        gateway_url="http://gateway.test",
        gateway_identity="gw_test",
        client=client,
    )


class Env:
    def __init__(
        self,
        tmp_path: Path,
        gateway: MockGateway,
        *,
        approval: bool | None | Callable[[Any], Any] = True,
        origin_session_key: str | None = "conversation_test",
        allow_unowned_tasks: bool = False,
        client: Any | None = None,
    ) -> None:
        self.gateway = gateway
        self.client = client if client is not None else gateway.client()
        self.runtime = _runtime(self.client)
        self.invocations: set[str] = set()
        self.sessions: set[str] = set()
        self.bindings: set[str] = set()
        self.approval_requests: list[Any] = []

        async def approve(request: Any) -> bool:
            self.approval_requests.append(request)
            if callable(approval):
                decision = approval(request)
                if asyncio.iscoroutine(decision):
                    decision = await decision
                return bool(decision)
            return bool(approval)

        approval_handler = approve if approval is not None else None
        self.ops = build_forge_agent_operations(
            workspace=tmp_path,
            client=self.client,
            runtime=self.runtime,
            tool_ids=["demo.query", "demo.action", "demo.session"],
            runtime_invocation_ids=self.invocations,
            runtime_session_ids=self.sessions,
            runtime_task_binding_ids=self.bindings,
            origin_session_key=origin_session_key,
            allow_unowned_tasks=allow_unowned_tasks,
            approval=approval_handler,
        )

    async def close(self) -> None:
        await self.client.close()


async def _call(
    env: Any,
    name: str,
    arguments: dict[str, Any],
    *,
    caller_id: str = "paos:test",
) -> Any:
    ops = env.ops if hasattr(env, "ops") else env
    tool = ops.get(name)
    assert tool is not None
    return await ops.invoke(tool, arguments, caller_id=caller_id)


async def _create_task(env: Env, description: str = "demo task") -> str:
    result = await _call(env, "forge_task_create", {"task_description": description})
    assert result.is_error is False, result.content
    return result.details["task_id"]


def _posts(gateway: MockGateway, start: int = 0) -> list[tuple[str, str, dict[str, Any] | None]]:
    return [
        item for item in gateway.requests[start:] if item[0] == "POST"
    ]


@pytest.mark.asyncio
async def test_binding_freezes_specs_and_rejects_drift(tmp_path: Path) -> None:
    gateway = MockGateway()
    client = gateway.client()
    runtime = _runtime(client)
    resolver = ForgeSkillBindingResolver(runtime)
    try:
        candidate = await resolver.preview(["demo.query", "demo.action"])
        binding = await resolver.freeze(candidate, task_id="task_probe")
        assert binding.tool("demo.action").semantics == "action"
        assert binding.tool_ids == ("demo.action", "demo.query")
        assert binding.gateway_identity == "gw_test"

        with pytest.raises(ForgeSkillBindingError, match="not action"):
            await resolver.validate_tool(binding, "demo.query", "action")

        gateway.specs["demo.action"]["description"] = "changed after binding"
        with pytest.raises(ForgeSkillBindingError, match="changed"):
            await resolver.validate_tool(binding, "demo.action", "action")

        gateway.context_ready["demo.session"] = False
        with pytest.raises(ForgeSkillBindingError, match="not ready"):
            await resolver.preview(["demo.action", "demo.session"])
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_task_creation_rechecks_activation_candidate(tmp_path: Path) -> None:
    gateway = MockGateway()
    client = gateway.client()
    runtime = _runtime(client)
    resolver = ForgeSkillBindingResolver(runtime)
    try:
        candidate = await resolver.preview(["demo.query", "demo.action"])
        gateway.specs["demo.query"]["description"] = "changed after activation"
        ops = build_forge_agent_operations(
            workspace=tmp_path,
            client=client,
            runtime=runtime,
            binding_candidate=candidate,
            origin_session_key="conversation_test",
        )
        result = await _call(
            ops, "forge_task_create", {"task_description": "must not be stored"}
        )
        assert result.is_error is True
        assert "changed after preview" in result.content[0]["text"]
        assert ops.coordinator.store.active() is None
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_task_bound_query_is_durable_and_finalizes(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        result = await _call(
            env,
            "forge_tool_query",
            {
                "task_id": task_id,
                "tool_id": "demo.query",
                "arguments": {"detail": True},
            },
        )
        assert result.is_error is False
        assert "completed for AgentTask" in result.content[0]["text"]
        record = env.ops.coordinator.get_task(task_id).execution_records[0]
        assert record.status == "succeeded"
        assert record.caller_id.startswith(f"paos:{task_id}:tool_")
        assert record.host_caller_id == "paos:test"
        assert env.ops.coordinator.get_task(task_id).origin_session_key == (
            "conversation_test"
        )
        query_posts = [
            item
            for item in gateway.requests
            if item[0] == "POST"
            and item[1] == "/tools/demo.query_endpoint/read:invoke"
        ]
        assert len(query_posts) == 1
        assert query_posts[0][2]["caller_id"] == record.caller_id

        final = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert final.is_error is False
        assert final.details["task"]["status"] == "succeeded"
        assert final.details["outcome"] == "tool_execution_succeeded"
        assert final.details["semantic_verification"] == "not_performed"
        assert "not semantic verification" in final.content[0]["text"]

        reopened = AgentTaskStore(tmp_path)
        assert reopened.get(task_id).status == AgentTaskStatus.SUCCEEDED
        assert reopened.get(task_id).outcome == AgentTaskOutcome.TOOL_EXECUTION_SUCCEEDED
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_action_admission_is_not_completion(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert started.is_error is False
        assert "Admission is not completion" in started.content[0]["text"]
        invocation_id = started.details["invocation_id"]
        assert invocation_id in env.invocations
        first_record = env.ops.coordinator.get_task(task_id).execution_records[0]
        assert first_record.status == "accepted"
        assert first_record.host_caller_id == "paos:test"
        assert env.approval_requests[-1].action == "start_action"
        assert env.approval_requests[-1].caller_id == "paos:test"
        assert env.approval_requests[-1].origin_session_key == "conversation_test"
        assert env.approval_requests[-1].binding_id == first_record.skill_binding_id
        assert (
            env.approval_requests[-1].tool_spec_sha256
            == first_record.tool_spec_sha256
        )
        assert (
            env.approval_requests[-1].runtime_instance_id
            == env.runtime.runtime_instance_id
        )
        second = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {"other": True}},
        )
        assert second.is_error is True
        assert "non-terminal" in second.content[0]["text"]

        blocked = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert blocked.is_error is True
        assert "non-terminal" in blocked.content[0]["text"]

        gateway.invocations[invocation_id]["phase"] = "running"
        status = await _call(
            env,
            "forge_tool_action_status",
            {"task_id": task_id, "invocation_id": invocation_id},
        )
        assert status.is_error is False
        assert status.details["status"] == "running"
        assert "not a terminal state" in status.content[0]["text"]
        assert (await _call(env, "forge_task_finalize", {"task_id": task_id})).is_error

        gateway.invocations[invocation_id]["phase"] = "completed"
        gateway.invocations[invocation_id]["result"] = {
            "status": "succeeded",
            "outputs": {"moved": True},
        }
        result = await _call(
            env,
            "forge_tool_action_result",
            {"task_id": task_id, "invocation_id": invocation_id},
        )
        assert result.is_error is False
        assert result.details["status"] == "succeeded"

        final = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert final.is_error is False
        assert final.details["task"]["status"] == "succeeded"
        assert final.details["outcome"] == "tool_execution_succeeded"
        assert final.details["semantic_verification"] == "not_performed"
        assert invocation_id not in env.invocations
        assert not env.bindings
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_lost_action_response_is_unknown_and_reconciled_without_post(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    gateway.action_behavior = "lost_response"
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert started.is_error is True
        assert started.details["remote_state"] == "unknown"
        task = env.ops.coordinator.get_task(task_id)
        record = task.execution_records[0]
        assert record.status == "unknown"
        assert record.invocation_id
        invocation_id = record.invocation_id
        assert invocation_id in env.invocations
        assert task.binding_id in env.bindings

        before = len(gateway.requests)
        resend = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert resend.is_error is True
        assert "reconcile" in resend.content[0]["text"]
        assert len(gateway.requests) == before

        gateway.invocations[invocation_id]["phase"] = "succeeded"
        gateway.invocations[invocation_id]["result"] = {
            "status": "succeeded",
            "outputs": {"moved": True},
        }
        client2 = gateway.client()
        runtime2 = _runtime(client2)
        ops2 = build_forge_agent_operations(
            workspace=tmp_path,
            client=client2,
            runtime=runtime2,
            tool_ids=["demo.query", "demo.action", "demo.session"],
            runtime_invocation_ids=env.invocations,
            runtime_session_ids=env.sessions,
            runtime_task_binding_ids=env.bindings,
            origin_session_key="conversation_test",
        )
        try:
            post_count = len(_posts(gateway))
            report = await ops2.reconcile()
            assert record.record_id in report.reconciled
            assert invocation_id in report.released_invocations
            assert len(_posts(gateway)) == post_count
            assert (
                ops2.coordinator.get_task(task_id).execution_records[0].status
                == "succeeded"
            )
            final = await _call(ops2, "forge_task_finalize", {"task_id": task_id})
            assert final.is_error is False
            assert invocation_id not in env.invocations
            assert not env.bindings
        finally:
            await client2.close()
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_timeout_without_invocation_identity_is_not_resent(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    gateway.action_behavior = "timeout"
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert started.is_error is True
        assert started.details["remote_state"] == "unknown"
        record = env.ops.coordinator.get_task(task_id).execution_records[0]
        assert record.status == "unknown"
        assert record.invocation_id is None
        assert not env.invocations

        before = len(gateway.requests)
        report = await env.ops.reconcile()
        assert any("no remote invocation identity" in item for item in report.unresolved)
        assert len(gateway.requests) > before
        assert not _posts(gateway, before)
        assert env.ops.coordinator.get_task(task_id).execution_records[0].status == (
            "unknown"
        )
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_pre_dispatch_rejection_can_be_retried(tmp_path: Path) -> None:
    gateway = MockGateway()
    gateway.action_behavior = "pre_dispatch_rejection"
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        rejected = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert rejected.is_error is True
        record = env.ops.coordinator.get_task(task_id).execution_records[0]
        assert record.status == "failed"
        assert record.rejected_before_dispatch is True
        assert not env.invocations

        gateway.action_behavior = "accept"
        accepted = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert accepted.is_error is False
        assert accepted.details["invocation_id"] in env.invocations
    finally:
        await env.close()


@pytest.mark.parametrize(
    ("tool", "tool_id", "limit", "corrected"),
    [
        ("forge_tool_start_action", "demo.action", 60_000, 60_000),
        ("forge_tool_start_action", "demo.action", 30_000, None),
        ("forge_tool_query", "demo.query", 15_000, 15_000),
    ],
)
async def test_timeout_limit_rejection_allows_corrected_call_in_same_task(
    action_env: Env, tool: str, tool_id: str, limit: int, corrected: int | None
) -> None:
    env = action_env
    env.gateway.invoke_timeout_limit = limit
    task_id = await _create_task(env)
    parameters = {"task_id": task_id, "tool_id": tool_id, "arguments": {}}
    rejected = await _call(env, tool, {**parameters, "timeout_ms": 120_000})
    assert rejected.is_error and rejected.details["status_code"] == 400
    assert rejected.details["error_code"] is None
    assert rejected.details["rejected_before_dispatch"]
    assert rejected.details["execution"]["tool_id"] == tool_id
    assert len(_posts(env.gateway)) == 1 and not env.gateway.invocations
    record = env.ops.coordinator.get_task(task_id).execution_records[0]
    assert record.status == "failed" and record.rejected_before_dispatch
    assert record.invocation_id is None and record.attempt_id is None
    assert "omit timeout_ms" in rejected.content[0]["text"].lower()

    await env.ops.reconcile()
    assert env.ops.coordinator.get_task(task_id).execution_records[0].status == "failed"
    if corrected is not None:
        parameters["timeout_ms"] = corrected
    accepted = await _call(env, tool, parameters)
    assert not accepted.is_error
    posts = _posts(env.gateway)
    assert [body.get("timeout_ms") for _, _, body in posts] == [120_000, corrected]
    assert all(body["arguments"] == {} for _, _, body in posts)
    if tool_id == "demo.action":
        assert len(env.approval_requests) == 2
        invocation_id = accepted.details["invocation_id"]
        env.gateway.invocations[invocation_id]["phase"] = "succeeded"
        await env.ops.coordinator.read_action(task_id, invocation_id)
    assert (await env.ops.coordinator.finalize_task(task_id)).status == AgentTaskStatus.SUCCEEDED
    await _create_task(env)


@pytest.mark.parametrize(
    ("status", "extra"),
    [
        (400, {"data": {"invocation_id": "inv_existing"}}),
        (400, {"data": {"attempt_id": "attempt_existing"}}),
        (400, {"invocation_id": "inv_existing", "data": {}}),
        (400, {"error": {"attempt_id": "attempt_existing"}}),
        (400, {"msg": "timeout_ms must not exceed configured tools.invoke_timeout_ms maximum 120000"}),
        (400, {"error": {"code": "FORGE_TOOL_INVOKE_TIMEOUT"}}),
        (400, {"message": "invalid response from downstream"}),
        (408, {}),
        (500, {}),
    ],
)
async def test_ambiguous_gateway_failure_keeps_dispatch_guard(
    tmp_path: Path, status: int, extra: dict[str, Any]
) -> None:
    class AmbiguousGateway(MockGateway):
        def handler(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/tools/demo.action:invoke":
                self.requests.append((request.method, request.url.path, json.loads(request.content)))
                return httpx.Response(
                    status,
                    json={
                        "ok": False,
                        "message": (
                            "timeout_ms must not exceed configured tools.invoke_timeout_ms "
                            "maximum 60000"
                        ),
                        **extra,
                    },
                )
            return super().handler(request)

    env = Env(tmp_path, AmbiguousGateway())
    try:
        task_id = await _create_task(env)
        parameters = {"task_id": task_id, "tool_id": "demo.action", "arguments": {}}
        failed = await _call(env, "forge_tool_start_action", {**parameters, "timeout_ms": 120_000})
        assert failed.is_error
        record = env.ops.coordinator.get_task(task_id).execution_records[0]
        assert record.status == "unknown" and not record.rejected_before_dispatch
        assert "omit timeout_ms" not in failed.content[0]["text"].lower()
        assert (await _call(env, "forge_tool_start_action", parameters)).is_error
        await env.ops.coordinator.finalize_task(task_id)
        assert (await _call(env, "forge_task_create", {"task_description": "retry"})).is_error
        assert len(_posts(env.gateway)) == 1
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_task_and_shared_session_ownership(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        task_session = await _call(
            env,
            "forge_tool_start_session",
            {
                "task_id": task_id,
                "tool_id": "demo.session",
                "arguments": {},
                "ownership": "task",
            },
        )
        assert task_session.is_error is False
        task_invocation = task_session.details["invocation_id"]
        assert "must be stopped before" in task_session.content[0]["text"]

        stopped = await _call(
            env,
            "forge_tool_stop_session",
            {"task_id": task_id, "invocation_id": task_invocation},
        )
        assert stopped.is_error is False
        assert stopped.details["stopped"] is False
        assert "not proof" in stopped.content[0]["text"]
        assert (await _call(env, "forge_task_finalize", {"task_id": task_id})).is_error

        gateway.invocations[task_invocation]["phase"] = "stopped"
        observed = await _call(
            env,
            "forge_tool_session_status",
            {"task_id": task_id, "invocation_id": task_invocation},
        )
        assert observed.details["status"] == "stopped"

        shared_session = await _call(
            env,
            "forge_tool_start_session",
            {
                "task_id": task_id,
                "tool_id": "demo.session",
                "arguments": {},
                "ownership": "shared",
            },
        )
        assert shared_session.is_error is False
        shared_invocation = shared_session.details["invocation_id"]
        protected = await _call(
            env,
            "forge_tool_stop_session",
            {"task_id": task_id, "invocation_id": shared_invocation},
        )
        assert protected.is_error is True
        assert "must be stopped by its Runtime owner" in protected.content[0]["text"]

        invalid = await _call(
            env,
            "forge_tool_start_session",
            {
                "task_id": task_id,
                "tool_id": "demo.session",
                "arguments": {},
                "ownership": "runtime",
            },
        )
        assert invalid.is_error is True
        assert "ownership" in invalid.content[0]["text"]

        final = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert final.is_error is False
        assert final.details["task"]["status"] == "succeeded"
        assert task_invocation not in env.sessions
        assert shared_invocation in env.sessions
        assert env.bindings  # shared Session still owns a Runtime reference

        gateway.invocations[shared_invocation]["phase"] = "stopped"
        report = await env.ops.reconcile()
        assert shared_invocation in report.released_sessions
        assert not env.sessions
        assert not env.bindings
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_invocation_ownership_is_checked_before_gateway_access(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        first = await _create_task(env, "first task")
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": first, "tool_id": "demo.action", "arguments": {}},
        )
        invocation_id = started.details["invocation_id"]
        gateway.invocations[invocation_id]["phase"] = "completed"
        gateway.invocations[invocation_id]["result"] = {"status": "succeeded"}
        await _call(
            env,
            "forge_tool_action_result",
            {"task_id": first, "invocation_id": invocation_id},
        )
        assert (
            await _call(env, "forge_task_finalize", {"task_id": first})
        ).is_error is False

        second = await _create_task(env, "second task")
        before = len(gateway.requests)
        result = await _call(
            env,
            "forge_tool_action_status",
            {"task_id": second, "invocation_id": invocation_id},
        )
        assert result.is_error is True
        assert "does not belong" in result.content[0]["text"]
        assert len(gateway.requests) == before
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_only_one_nonterminal_task_occupies_the_slot(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        first = await _create_task(env, "first task")
        second = await _call(
            env, "forge_task_create", {"task_description": "second task"}
        )
        assert second.is_error is True
        assert "still non-terminal" in second.content[0]["text"]
        assert env.ops.coordinator.store.active().task_id == first
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_runtime_reconciliation_releases_terminal_unknown_action(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        invocation_id = started.details["invocation_id"]
        env.ops.coordinator.observe_action(
            task_id,
            invocation_id,
            {"ok": True, "data": {"invocation_id": invocation_id, "phase": "unknown"}},
        )
        failed = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert failed.is_error is True
        task = env.ops.coordinator.get_task(task_id)
        assert task.status == AgentTaskStatus.FAILED
        assert task.binding_id in env.bindings

        state_store = RuntimeStateStore(tmp_path / "state")
        binding = task.primary_skill_binding
        state_store.save(
            RuntimeState(
                skill_name=binding.skill_name,
                profile=binding.runtime_profile,
                status="running",
                flow_name="probe",
                gateway_url=binding.gateway_url,
                runtime_instance_id=binding.runtime_instance_id,
                gateway_identity=binding.gateway_identity,
                active_invocations=(invocation_id,),
                active_task_bindings=(binding.binding_id,),
            )
        )
        gateway.invocations[invocation_id]["phase"] = "succeeded"
        gateway.invocations[invocation_id]["result"] = {"status": "succeeded"}
        before = len(gateway.requests)
        report = await reconcile_runtime_references(
            binding.skill_name,
            states=state_store,
            tasks=env.ops.coordinator.store,
            client=env.client,
        )
        assert report.released_invocations == [invocation_id]
        assert report.released_bindings == [binding.binding_id]
        assert report.unresolved == []
        assert not _posts(gateway, before)
        updated = state_store.load(binding.skill_name)
        assert updated is not None
        assert updated.active_invocations == ()
        assert updated.active_sessions == ()
        assert updated.active_task_bindings == ()
        recovered = env.ops.coordinator.get_task(task_id)
        assert recovered.status == AgentTaskStatus.FAILED
        assert recovered.execution_records[0].status == "succeeded"
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_runtime_reconciliation_refuses_changed_gateway_identity(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        invocation_id = started.details["invocation_id"]
        env.ops.coordinator.observe_action(
            task_id,
            invocation_id,
            {"ok": True, "data": {"invocation_id": invocation_id, "phase": "unknown"}},
        )
        await _call(env, "forge_task_finalize", {"task_id": task_id})
        task = env.ops.coordinator.get_task(task_id)
        binding = task.primary_skill_binding
        state_store = RuntimeStateStore(tmp_path / "state")
        original = RuntimeState(
            skill_name=binding.skill_name,
            profile=binding.runtime_profile,
            status="running",
            flow_name="probe",
            gateway_url=binding.gateway_url,
            runtime_instance_id=binding.runtime_instance_id,
            gateway_identity="different_gateway",
            active_invocations=(invocation_id,),
            active_task_bindings=(binding.binding_id,),
        )
        state_store.save(original)
        before = len(gateway.requests)
        report = await reconcile_runtime_references(
            binding.skill_name,
            states=state_store,
            tasks=env.ops.coordinator.store,
            client=env.client,
        )
        assert any("Gateway identity changed" in item for item in report.unresolved)
        assert len(gateway.requests) == before + 1
        assert gateway.requests[-1][1] == "/tools"
        assert not _posts(gateway, before)
        unchanged = state_store.load(binding.skill_name)
        assert unchanged == original
        assert (
            env.ops.coordinator.get_task(task_id).execution_records[0].status
            == "unknown"
        )
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_tool_declarations_are_strict_and_task_bound(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        names = {tool.name for tool in env.ops.tools}
        assert {
            "forge_task_create",
            "forge_task_get",
            "forge_task_finalize",
            "forge_task_cancel",
            "forge_tool_query",
            "forge_tool_start_action",
            "forge_tool_action_status",
            "forge_tool_action_result",
            "forge_tool_cancel_action",
            "forge_tool_start_session",
            "forge_tool_session_status",
            "forge_tool_session_result",
            "forge_tool_stop_session",
        } <= names
        assert env.ops.has_tool("forge_tool_query")
        assert any(
            declaration["name"] == "forge_tool_query"
            for declaration in env.ops.declarations
        )
        assert "no semantic verifier is configured" in env.ops.context_text
        assert "Host approval" in env.ops.context_text
        assert "conversation_test" in env.ops.context_text
        missing = await env.ops.execute(
            "forge_task_get", {"task_id": "task_missing"}, caller_id="paos:test"
        )
        assert missing.is_error is True
        assert missing.details["error"] == "agent_task"
        action = env.ops.get("forge_tool_start_action")
        assert action is not None
        parameters = action.declaration()["parameters"]
        assert parameters["additionalProperties"] is False
        assert parameters["required"] == ["task_id", "tool_id", "arguments"]
        hint = parameters["properties"]["timeout_ms"]["description"]
        assert "omit" in hint.lower() and "tools.invoke_timeout_ms" in hint
        assert "observation" in hint.lower()
        session = env.ops.get("forge_tool_start_session")
        assert session is not None
        assert session.declaration()["parameters"]["properties"]["ownership"] == {
            "type": "string",
            "enum": ["task", "shared"],
        }
        with pytest.raises(AgentTaskError):
            await env.ops.coordinator.start_session(
                "task_missing",
                "demo.session",
                {},
                ownership="runtime",  # type: ignore[arg-type]
            )
    finally:
        await env.close()


async def _allow(_request: Any) -> bool:
    return True


class GatedActionClient:
    """Hold both binding probes until two callers have passed the early guard."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.armed = False
        self.action_checks = 0
        self.both_checked = asyncio.Event()
        self.action_posts = 0

    async def get_tool(self, tool_id: str) -> dict[str, Any]:
        if tool_id == "demo.action" and self.armed:
            self.action_checks += 1
            if self.action_checks >= 2:
                self.both_checked.set()
            await self.both_checked.wait()
        return await self.inner.get_tool(tool_id)

    async def get_tool_context(self, tool_id: str) -> dict[str, Any]:
        return await self.inner.get_tool_context(tool_id)

    async def invoke_action(
        self,
        tool_id: str,
        arguments: dict[str, Any],
        *,
        caller_id: str | None = None,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        self.action_posts += 1
        return await self.inner.invoke_action(
            tool_id,
            arguments,
            caller_id=caller_id,
            timeout_ms=timeout_ms,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


@pytest.mark.asyncio
async def test_task_access_is_scoped_to_conversation(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        other = build_forge_agent_operations(
            workspace=tmp_path,
            client=env.client,
            runtime=env.runtime,
            tool_ids=["demo.query", "demo.action", "demo.session"],
            origin_session_key="another_conversation",
            approval=_allow,
        )
        before = len(gateway.requests)
        calls = [
            ("forge_task_get", {"task_id": task_id}),
            ("forge_task_finalize", {"task_id": task_id}),
            ("forge_task_cancel", {"task_id": task_id}),
            (
                "forge_tool_query",
                {"task_id": task_id, "tool_id": "demo.query", "arguments": {}},
            ),
            (
                "forge_tool_action_status",
                {"task_id": task_id, "invocation_id": "inv_missing"},
            ),
            (
                "forge_tool_session_status",
                {"task_id": task_id, "invocation_id": "inv_missing"},
            ),
        ]
        for name, arguments in calls:
            result = await _call(other, name, arguments)
            assert result.is_error is True
            assert "another conversation" in result.content[0]["text"]
            assert "task" not in result.details
        assert len(gateway.requests) == before

        unbound = build_forge_agent_operations(
            workspace=tmp_path,
            client=env.client,
            runtime=env.runtime,
            tool_ids=["demo.query", "demo.action", "demo.session"],
            origin_session_key=None,
            allow_unowned_tasks=False,
            approval=_allow,
        )
        denied = await _call(unbound, "forge_task_get", {"task_id": task_id})
        assert denied.is_error is True
        assert "not bound to a conversation" in denied.content[0]["text"]
        create_denied = await _call(
            unbound, "forge_task_create", {"task_description": "no owner"}
        )
        assert create_denied.is_error is True
        assert "origin_session_key" in create_denied.content[0]["text"]

        invalid_caller = await env.ops.invoke(
            "forge_task_get",
            {"task_id": task_id},
            caller_id="",
        )
        assert invalid_caller.is_error is True
        assert invalid_caller.details["error"] == "invalid_caller_id"
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_unowned_tasks_require_explicit_policy(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(
        tmp_path,
        gateway,
        origin_session_key=None,
        allow_unowned_tasks=True,
    )
    try:
        task_id = await _create_task(env, "unowned task")
        assert env.ops.coordinator.get_task(task_id).origin_session_key is None
        visible = await _call(env, "forge_task_get", {"task_id": task_id})
        assert visible.is_error is False

        strict_owner = build_forge_agent_operations(
            workspace=tmp_path,
            client=env.client,
            runtime=env.runtime,
            tool_ids=["demo.query", "demo.action", "demo.session"],
            origin_session_key="conversation_test",
            allow_unowned_tasks=False,
            approval=_allow,
        )
        denied = await _call(strict_owner, "forge_task_get", {"task_id": task_id})
        assert denied.is_error is True
        assert "no conversation owner" in denied.content[0]["text"]

        no_owner = build_forge_agent_operations(
            workspace=tmp_path,
            client=env.client,
            runtime=env.runtime,
            tool_ids=["demo.query", "demo.action", "demo.session"],
            origin_session_key=None,
            allow_unowned_tasks=False,
            approval=_allow,
        )
        denied = await _call(no_owner, "forge_task_get", {"task_id": task_id})
        assert denied.is_error is True
        assert "no conversation owner" in denied.content[0]["text"]
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_physical_dispatch_requires_host_approval(tmp_path: Path) -> None:
    gateway = MockGateway()
    closed = Env(tmp_path / "closed", gateway, approval=None)
    try:
        assert closed.ops.get("forge_tool_start_action") is None
        assert closed.ops.get("forge_tool_start_session") is None
        blocked = await closed.ops.execute(
            "forge_tool_start_action",
            {
                "task_id": "task_missing",
                "tool_id": "demo.action",
                "arguments": {},
            },
            caller_id="paos:test",
        )
        assert blocked.is_error is True
        assert blocked.details["error"] == "tool_not_available"
    finally:
        await closed.close()

    denied = Env(tmp_path / "denied", gateway, approval=False)
    try:
        task_id = await _create_task(denied)
        before = len(gateway.requests)
        result = await _call(
            denied,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert result.is_error is True
        assert result.details["error"] == "approval_denied"
        assert "denied" in result.content[0]["text"]
        assert len(gateway.requests) == before
        assert denied.approval_requests[-1].action == "start_action"
        assert not _posts(gateway, before)
    finally:
        await denied.close()

    allowed = Env(tmp_path / "allowed", gateway, approval=True)
    try:
        task_id = await _create_task(allowed)
        result = await _call(
            allowed,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert result.is_error is False
        assert allowed.approval_requests[-1].action == "start_action"
        assert allowed.approval_requests[-1].caller_id == "paos:test"
        assert allowed.approval_requests[-1].origin_session_key == "conversation_test"
        assert allowed.ops.coordinator.get_task(task_id).execution_records[0].host_caller_id == (
            "paos:test"
        )
    finally:
        await allowed.close()


@pytest.mark.asyncio
async def test_concurrent_actions_reserve_only_one_record(tmp_path: Path) -> None:
    gateway = MockGateway()
    real_client = gateway.client()
    gated = GatedActionClient(real_client)
    env = Env(tmp_path, gateway, client=gated)
    try:
        task_id = await _create_task(env)
        gated.armed = True
        first, second = await asyncio.gather(
            _call(
                env,
                "forge_tool_start_action",
                {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
            ),
            _call(
                env,
                "forge_tool_start_action",
                {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
            ),
        )
        results = [first, second]
        assert sum(1 for result in results if result.is_error is False) == 1
        rejected = next(result for result in results if result.is_error is True)
        assert "non-terminal" in rejected.content[0]["text"]
        assert gated.action_posts == 1
        task = env.ops.coordinator.get_task(task_id)
        assert len(task.execution_records) == 1
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_finalize_rechecks_current_record_before_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        await _call(
            env,
            "forge_tool_query",
            {"task_id": task_id, "tool_id": "demo.query", "arguments": {}},
        )
        store = env.ops.coordinator.store
        original_update = store.update
        injected = False

        def racing_update(
            task_id: str,
            mutate: Any,
            *,
            event_type: str,
            payload: dict[str, Any] | None = None,
        ) -> Any:
            nonlocal injected
            if event_type == "task_finalized" and not injected:
                injected = True

                def append(current: Any) -> None:
                    current.execution_records.append(
                        ToolExecutionRecord(
                            record_id="tool_race",
                            tool_id="demo.action",
                            semantics="action",
                            caller_id="paos:race",
                            arguments={},
                            status="pending",
                        )
                    )

                original_update(task_id, append, event_type="race_append")
            return original_update(
                task_id,
                mutate,
                event_type=event_type,
                payload=payload,
            )

        monkeypatch.setattr(store, "update", racing_update)
        result = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert result.is_error is True
        assert "non-terminal" in result.content[0]["text"]
        task = env.ops.coordinator.get_task(task_id)
        assert task.status == AgentTaskStatus.EXECUTING
        assert task.outcome is None
        assert any(record.record_id == "tool_race" for record in task.execution_records)
    finally:
        await env.close()


@pytest.mark.parametrize(
    ("response", "default", "expected"),
    [
        ({"data": {"phase": "completed"}}, "running", "unknown"),
        (
            {"data": {"phase": "completed", "result": {"status": "succeeded"}}},
            "running",
            "succeeded",
        ),
        ({"data": {"phase": "succeeded"}}, "running", "succeeded"),
        (
            {
                "data": {
                    "status": "available",
                    "result": {"status": "succeeded", "outcome": "failed"},
                }
            },
            "running",
            "failed",
        ),
        (
            {"data": {"status": "available", "result": {"status": "succeeded"}}},
            "running",
            "succeeded",
        ),
        (
            {"data": {"status": "available", "result": {"status": "completed"}}},
            "running",
            "running",
        ),
        ({"data": {"phase": "running"}}, "accepted", "running"),
    ],
)
def test_tool_status_requires_explicit_action_outcome(
    response: dict[str, Any], default: str, expected: str
) -> None:
    assert tool_status_from_response(response, default=default) == expected


@pytest.mark.asyncio
async def test_action_start_returns_terminal_evidence_within_bounded_observation(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    gateway.action_complete_after_status_polls = 1
    env = Env(tmp_path, gateway)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert started.is_error is False, started.content
        assert started.details["status"] == "succeeded"
        assert started.details["terminal"] is True
        assert started.details["remote_state"] == "succeeded"
        assert started.details["task_success_implied"] is False
        assert started.details["execution"]["status"] == "succeeded"
        assert "moved" in started.content[0]["text"]
        invocation_id = started.details["invocation_id"]
        assert invocation_id
        assert invocation_id not in env.invocations
        assert [request.action for request in env.approval_requests] == ["start_action"]
        assert sum(
            1
            for method, path, _ in gateway.requests
            if method == "POST" and path == "/tools/demo.action:invoke"
        ) == 1
        task = env.ops.coordinator.get_task(task_id)
        record = task.execution_records[0]
        assert record.status == "succeeded"
        assert record.terminal
        final = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert final.is_error is False
        assert final.details["task"]["status"] == "succeeded"
        assert any(
            event["event_type"] == "action_observed"
            for event in env.ops.coordinator.store.events(task_id)
        )
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_action_start_reads_result_before_persisting_completed_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway = MockGateway()
    gateway.action_complete_after_status_polls = 1
    env = Env(tmp_path, gateway)
    observed_statuses: list[tuple[str, str, bool]] = []
    store = env.ops.coordinator.store
    original_update = store.update

    def capture_update(
        task_id: str,
        mutate: Any,
        *,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        result = original_update(
            task_id, mutate, event_type=event_type, payload=payload
        )
        if event_type == "action_observed":
            record = result.execution_records[0]
            observed_statuses.append((event_type, record.status, record.terminal))
        return result

    monkeypatch.setattr(store, "update", capture_update)
    try:
        task_id = await _create_task(env)
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert started.is_error is False, started.content
        assert started.details["status"] == "succeeded"
        assert observed_statuses == [("action_observed", "succeeded", True)]
        invocation_id = started.details["invocation_id"]
        paths = [path for _, path, _ in gateway.requests]
        status_index = paths.index(f"/invocations/{invocation_id}")
        result_index = paths.index(f"/invocations/{invocation_id}/result")
        assert status_index < result_index
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_action_start_bounded_wait_returns_pending_without_unknown(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    gateway.action_behavior = "running"
    env = Env(tmp_path, gateway)
    env.ops.action_observation_timeout_s = 0.05
    env.ops.action_observation_poll_interval_s = 0.01
    try:
        task_id = await _create_task(env)
        before = time.monotonic()
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        elapsed = time.monotonic() - before
        assert elapsed < 1.0
        assert started.is_error is False, started.content
        assert started.details["status"] == "running"
        assert started.details["terminal"] is False
        assert started.details["remote_state"] == "running"
        assert started.details["status"] != "unknown"
        text = started.content[0]["text"]
        assert "Admission is not completion" in text
        assert "forge_tool_action_status" in text
        assert "same invocation_id" in text
        assert "do not start an identical action" in text
        invocation_id = started.details["invocation_id"]
        assert invocation_id in env.invocations
        assert [request.action for request in env.approval_requests] == ["start_action"]
        assert sum(
            1
            for method, path, _ in gateway.requests
            if method == "POST" and path == "/tools/demo.action:invoke"
        ) == 1
        task = env.ops.coordinator.get_task(task_id)
        record = task.execution_records[0]
        assert record.status == "running"
        assert record.terminal is False
        assert task.status == AgentTaskStatus.EXECUTING

        gateway.invocations[invocation_id]["phase"] = "completed"
        gateway.invocations[invocation_id]["result"] = {
            "status": "succeeded",
            "outputs": {"moved": True},
        }
        observed = await _call(
            env,
            "forge_tool_action_result",
            {"task_id": task_id, "invocation_id": invocation_id},
        )
        assert observed.is_error is False
        assert observed.details["status"] == "succeeded"
        final = await _call(env, "forge_task_finalize", {"task_id": task_id})
        assert final.is_error is False
        assert invocation_id not in env.invocations
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_action_start_bound_covers_slow_status_reads(tmp_path: Path) -> None:
    class SlowStatusClient:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        async def invocation_status(self, invocation_id: str) -> dict[str, Any]:
            await asyncio.sleep(10)
            return await self.inner.invocation_status(invocation_id)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

    gateway = MockGateway()
    client = SlowStatusClient(gateway.client())
    env = Env(tmp_path, gateway, client=client)
    env.ops.action_observation_timeout_s = 0.05
    env.ops.action_observation_poll_interval_s = 0.01
    try:
        task_id = await _create_task(env)
        before = time.monotonic()
        started = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        elapsed = time.monotonic() - before
        assert elapsed < 1.0
        assert started.is_error is False
        assert started.details["status"] == "accepted"
        assert started.details["terminal"] is False
        assert "observation_error" not in started.details
        record = env.ops.coordinator.get_task(task_id).execution_records[0]
        assert record.status == "accepted"
        assert record.terminal is False
        assert sum(
            1
            for method, path, _ in gateway.requests
            if method == "POST" and path == "/tools/demo.action:invoke"
        ) == 1
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_action_start_observation_cancellation_preserves_pending_state(
    tmp_path: Path,
) -> None:
    gateway = MockGateway()
    gateway.action_behavior = "running"
    env = Env(tmp_path, gateway)
    env.ops.action_observation_timeout_s = 5.0
    env.ops.action_observation_poll_interval_s = 0.02
    try:
        task_id = await _create_task(env)
        pending = asyncio.create_task(
            _call(
                env,
                "forge_tool_start_action",
                {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
            )
        )
        for _ in range(200):
            if any(path.startswith("/invocations/") for _, path, _ in gateway.requests):
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("action observation did not start")
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending

        assert [request.action for request in env.approval_requests] == ["start_action"]
        assert sum(
            1
            for method, path, _ in gateway.requests
            if method == "POST" and path == "/tools/demo.action:invoke"
        ) == 1
        task = env.ops.coordinator.get_task(task_id)
        record = task.execution_records[0]
        assert record.status in {"accepted", "running", "pending"}
        assert record.terminal is False
        assert task.status == AgentTaskStatus.EXECUTING
        assert record.invocation_id in env.invocations
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_tool_spec_drift_during_approval_blocks_dispatch(tmp_path: Path) -> None:
    gateway = MockGateway()

    def approve_and_mutate(_request: Any) -> bool:
        gateway.specs["demo.action"]["description"] = "changed during approval"
        return True

    env = Env(tmp_path, gateway, approval=approve_and_mutate)
    try:
        task_id = await _create_task(env)
        before = len(gateway.requests)
        result = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert result.is_error is True
        assert "changed after the task was bound" in result.content[0]["text"]
        assert not _posts(gateway, before)
        assert env.ops.coordinator.get_task(task_id).execution_records == []
    finally:
        await env.close()


@pytest.mark.asyncio
async def test_runtime_drift_during_approval_blocks_dispatch(tmp_path: Path) -> None:
    gateway = MockGateway()
    env = Env(tmp_path, gateway, approval=True)

    def approve_and_switch(_request: Any) -> bool:
        env.runtime.runtime_instance_id = "runtime_replaced"
        return True

    env.ops.approval = approve_and_switch
    try:
        task_id = await _create_task(env)
        before = len(gateway.requests)
        result = await _call(
            env,
            "forge_tool_start_action",
            {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
        )
        assert result.is_error is True
        assert result.details["error"] == "approval_denied"
        assert "Runtime instance changed" in result.content[0]["text"]
        assert not _posts(gateway, before)
        assert env.ops.coordinator.get_task(task_id).execution_records == []
    finally:
        await env.close()


@pytest.fixture
async def action_env(tmp_path: Path):
    env = Env(tmp_path, MockGateway())
    env.ops.action_observation_timeout_s = 0
    try:
        yield env
    finally:
        await env.close()


async def _start_demo_action(env: Env, task_id: str) -> Any:
    return await _call(
        env,
        "forge_tool_start_action",
        {"task_id": task_id, "tool_id": "demo.action", "arguments": {}},
    )


@pytest.mark.parametrize("loss", ["timeout", "transport_error", "lost_response"])
async def test_unresolved_action_blocks_new_task_after_restart(
    tmp_path: Path, action_env: Env, loss: str
) -> None:
    env = action_env
    task_id = await _create_task(env)
    env.gateway.action_behavior = loss
    await _start_demo_action(env, task_id)
    failed = await env.ops.coordinator.finalize_task(task_id)
    assert failed.status == AgentTaskStatus.FAILED
    record = failed.execution_records[0]
    assert record.status == "unknown" and not record.terminal
    assert not record.rejected_before_dispatch

    other = Env(tmp_path, env.gateway, origin_session_key="another_conversation")
    try:
        blocked = await _call(other, "forge_task_create", {"task_description": "retry"})
        assert blocked.is_error and "unresolved" in blocked.content[0]["text"]
        assert len(_posts(env.gateway)) == 1
        if record.invocation_id:
            env.gateway.invocations[record.invocation_id]["phase"] = "running"
            await env.ops.reconcile()
            blocked = await _call(other, "forge_task_create", {"task_description": "retry"})
            assert blocked.is_error
            env.gateway.invocations[record.invocation_id]["phase"] = "cancelled"
            await env.ops.coordinator.read_action(task_id, record.invocation_id)
            assert not env.invocations and not env.bindings
        else:
            assert "verify device state" in blocked.content[0]["text"]
            # An explicitly replaced generation has a different invocation namespace.
            other.runtime.runtime_instance_id = "new_runtime"
        await _create_task(other)
    finally:
        await other.close()


@pytest.mark.parametrize("finalize_first", [False, True])
async def test_cancel_unknown_action_with_remote_identity(
    action_env: Env, finalize_first: bool
) -> None:
    env = action_env
    task_id = await _create_task(env)
    env.gateway.action_behavior = "lost_response"
    result = await _start_demo_action(env, task_id)
    invocation_id = result.details["invocation_id"]
    if finalize_first:
        await env.ops.coordinator.finalize_task(task_id)
    task = await env.ops.coordinator.cancel_task(task_id)
    assert _posts(env.gateway)[-1][1] == f"/invocations/{invocation_id}/cancel"
    assert task.status == (AgentTaskStatus.FAILED if finalize_first else AgentTaskStatus.CANCELLING)
    assert not task.execution_records[0].terminal
    assert invocation_id in env.invocations and task.binding_id in env.bindings


async def test_replacement_runtime_cannot_read_or_cancel_old_invocation(
    tmp_path: Path, action_env: Env
) -> None:
    task_id = await _create_task(action_env)
    started = await _start_demo_action(action_env, task_id)
    invocation_id = started.details["invocation_id"]
    other = Env(tmp_path, MockGateway())
    other.runtime.runtime_instance_id = "replacement"
    assert other.gateway._invocation("action") == invocation_id
    try:
        assert (await other.ops.reconcile()).unresolved
        before = len(other.gateway.requests)
        for operation in ("forge_tool_action_status", "forge_tool_action_result", "forge_tool_cancel_action"):
            result = await _call(other, operation, {"task_id": task_id, "invocation_id": invocation_id})
            assert result.is_error
        assert (await _call(other, "forge_task_cancel", {"task_id": task_id})).is_error
        assert len(other.gateway.requests) == before
        assert action_env.ops.coordinator.get_task(task_id).execution_records[0].status == "accepted"
    finally:
        await other.close()


async def test_live_gateway_drift_blocks_dispatch_until_identity_recovers(action_env: Env) -> None:
    env = action_env
    task_id = await _create_task(env)
    env.gateway.identity = "replacement"
    assert any("identity changed" in item for item in (await env.ops.reconcile()).unresolved)
    assert (await _start_demo_action(env, task_id)).is_error
    assert not _posts(env.gateway)
    assert not env.ops.coordinator.get_task(task_id).execution_records
    env.gateway.identity = env.runtime.gateway_identity
    assert not (await _start_demo_action(env, task_id)).is_error
    env.gateway.identity = "replacement"
    assert (await _call(env, "forge_task_cancel", {"task_id": task_id})).is_error
    assert len(_posts(env.gateway)) == 1


@pytest.mark.parametrize("mode", ["status", "result", "completed", "recover"])
async def test_foreign_invocation_evidence_never_releases_action(
    action_env: Env, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = action_env
    task_id = await _create_task(env)
    invocation_id = (await _start_demo_action(env, task_id)).details["invocation_id"]
    env.gateway.invocations[invocation_id]["phase"] = "completed"

    async def wrong_response(_invocation: str) -> dict[str, Any]:
        return {"ok": True, "data": {
            "invocation_id": "other", "phase": "completed", "result": {"status": "succeeded"},
        }}

    method = "invocation_status" if mode == "status" else "invocation_result"
    monkeypatch.setattr(env.client, method, wrong_response)
    if mode == "recover":
        report = await env.ops.reconcile()
        assert any("different invocation" in message for message in report.unresolved)
    else:
        tool = "forge_tool_action_result" if mode == "result" else "forge_tool_action_status"
        result = await _call(env, tool, {"task_id": task_id, "invocation_id": invocation_id})
        assert result.is_error and "different invocation" in result.content[0]["text"]
    assert not env.ops.coordinator.get_task(task_id).execution_records[0].terminal
    assert invocation_id in env.invocations
    assert (await _start_demo_action(env, task_id)).is_error
    assert len(_posts(env.gateway)) == 1


@pytest.mark.parametrize("outcome", ["succeeded", "failed"])
async def test_recovery_waits_for_detailed_result(action_env: Env, outcome: str) -> None:
    env = action_env
    task_id = await _create_task(env)
    invocation_id = (await _start_demo_action(env, task_id)).details["invocation_id"]
    invocation = env.gateway.invocations[invocation_id]
    invocation["phase"] = "completed"
    pending = await env.ops.reconcile()
    assert not pending.released_invocations
    assert env.ops.coordinator.get_task(task_id).execution_records[0].status == "pending"
    invocation["result"] = {"status": outcome}
    recovered = await env.ops.reconcile()
    assert recovered.released_invocations == [invocation_id]
    assert env.ops.coordinator.get_task(task_id).execution_records[0].status == outcome
    assert len(_posts(env.gateway)) == 1


async def test_last_shared_session_observation_releases_binding(action_env: Env) -> None:
    env = action_env
    task_id = await _create_task(env)
    started = await _call(
        env,
        "forge_tool_start_session",
        {"task_id": task_id, "tool_id": "demo.session", "arguments": {}, "ownership": "shared"},
    )
    invocation_id = started.details["invocation_id"]
    task = await env.ops.coordinator.finalize_task(task_id)
    assert task.terminal and task.binding_id in env.bindings
    env.gateway.invocations[invocation_id]["phase"] = "stopped"
    await env.ops.coordinator.read_session(task_id, invocation_id)
    assert not env.sessions and not env.bindings


async def test_unknown_observation_reports_uncertainty_and_allows_cancel(
    action_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = action_env
    task_id = await _create_task(env)
    env.ops.action_observation_timeout_s = 1.0

    async def uncertain(invocation_id: str) -> dict[str, Any]:
        return {"ok": True, "data": {"invocation_id": invocation_id, "phase": "unknown"}}

    monkeypatch.setattr(env.client, "invocation_status", uncertain)
    started = await _start_demo_action(env, task_id)
    assert started.is_error and started.details["status"] == "unknown"
    assert not started.details["terminal"]
    invocation_id = started.details["invocation_id"]
    assert invocation_id in env.invocations
    await env.ops.coordinator.cancel_action(task_id, invocation_id)
    assert _posts(env.gateway)[-1][1] == f"/invocations/{invocation_id}/cancel"
    assert invocation_id in env.invocations


async def _start_session(env: Env, task_id: str, ownership: str = "task") -> str:
    started = await _call(env, "forge_tool_start_session", {
        "task_id": task_id, "tool_id": "demo.session", "arguments": {}, "ownership": ownership,
    })
    assert not started.is_error, started.content
    return started.details["invocation_id"]


async def test_ordered_benchmark_cleanup_survives_restart(action_env: Env) -> None:
    env = action_env
    task_id = await _create_task(env)
    policy = await _start_session(env, task_id)
    benchmark = await _start_session(env, task_id)
    start = len(env.gateway.requests)
    coord = env.ops.coordinator
    assert (await coord.cancel_task(task_id)).status == AgentTaskStatus.CANCELLING
    assert [p for _, p, _ in _posts(env.gateway, start)] == [f"/invocations/{benchmark}/stop"]
    # An accepted stop completes only at the episode boundary.
    env.gateway.invocations[benchmark]["phase"] = "stopping"
    await coord.cancel_and_wait(task_id, timeout_s=0.05)
    assert len(_posts(env.gateway, start)) == 1 and env.bindings
    env.gateway.invocations[benchmark]["phase"] = "stopped"
    resumed = Env(coord.workspace, env.gateway)
    try:
        await resumed.ops.reconcile()
        assert len(_posts(env.gateway, start)) == 1  # recovery is GET-only
        await resumed.ops.coordinator.cancel_task(task_id)
        assert [p for _, p, _ in _posts(env.gateway, start)] == [
            f"/invocations/{benchmark}/stop", f"/invocations/{policy}/stop",
        ]
        env.gateway.invocations[policy]["phase"] = "stopped"
        report = await env.ops.reconcile()
        assert not report.unresolved
        assert coord.get_task(task_id).status == AgentTaskStatus.CANCELLED
        assert not env.sessions and not env.bindings
        await _create_task(env)
    finally:
        await resumed.close()


async def test_cleanup_drives_sessions_without_repeating_controls(action_env: Env) -> None:
    env = action_env
    tid = await _create_task(env)
    a = await _start_session(env, tid)
    b = await _start_session(env, tid)
    shared = await _start_session(env, tid, "shared")
    start = len(env.gateway.requests)

    async def complete() -> None:
        for iid in (b, a):
            while not any(p == f"/invocations/{iid}/stop" for _, p, _ in _posts(env.gateway)):
                await asyncio.sleep(0.005)
            env.gateway.invocations[iid]["phase"] = "stopped"

    task, _ = await asyncio.wait_for(asyncio.gather(
        env.ops.coordinator.cancel_and_wait(tid, timeout_s=2), complete()
    ), timeout=3)
    assert task.status == AgentTaskStatus.CANCELLED
    assert env.sessions == {shared}
    assert [p for _, p, _ in _posts(env.gateway, start)] == [
        f"/invocations/{b}/stop", f"/invocations/{a}/stop",
    ]


async def test_cancelled_action_settles_only_on_terminal_observation(action_env: Env) -> None:
    env = action_env
    tid = await _create_task(env)
    iid = (await _start_demo_action(env, tid)).details["invocation_id"]
    coord = env.ops.coordinator
    await coord.cancel_task(tid)
    assert env.bindings
    env.gateway.invocations[iid]["phase"] = "cancelled"
    await coord.read_action(tid, iid)
    assert coord.get_task(tid).status == AgentTaskStatus.CANCELLED
    assert not env.bindings and not env.invocations


async def test_unidentified_consumer_protects_policy(action_env: Env) -> None:
    env = action_env
    tid = await _create_task(env)
    await _start_session(env, tid)
    env.gateway.action_behavior = "timeout"
    await _start_demo_action(env, tid)
    start = len(env.gateway.requests)
    task = await env.ops.coordinator.cancel_and_wait(tid, timeout_s=0.05)
    assert task.status == AgentTaskStatus.CANCELLING
    assert not _posts(env.gateway, start) and env.bindings
    assert (await _call(env, "forge_task_create", {"task_description": "retry"})).is_error


@pytest.mark.parametrize("kind", ["action", "session"])
async def test_interrupted_post_keeps_late_invocation_for_cleanup(
    tmp_path: Path, kind: str
) -> None:
    gateway = MockGateway()
    posted = asyncio.Event()
    release = asyncio.Event()

    async def slow_reply(request: httpx.Request) -> httpx.Response:
        response = gateway.handler(request)
        if request.url.path.endswith(":invoke"):
            posted.set()
            await release.wait()
        return response

    client = ForgeToolClient("http://gateway.test", transport=httpx.MockTransport(slow_reply))
    env = Env(tmp_path, gateway, client=client)
    try:
        tid = await _create_task(env)
        coro = _start_session(env, tid) if kind == "session" else _start_demo_action(env, tid)
        operation = asyncio.create_task(coro)
        await asyncio.wait_for(posted.wait(), timeout=1)
        operation.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await operation
        record = env.ops.coordinator.get_task(tid).execution_records[0]
        assert record.invocation_id in gateway.invocations
        assert record.status == "accepted"
        await env.ops.coordinator.cancel_task(tid)
        verb = "stop" if kind == "session" else "cancel"
        assert len(_posts(gateway)) == 2
        assert _posts(gateway)[-1][1] == f"/invocations/{record.invocation_id}/{verb}"
    finally:
        await env.close()


def test_terminal_operator_can_clean_up_another_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from PhyAgentOS.cli.app import app
    from PhyAgentOS.cli.commands import agent_setup
    from PhyAgentOS.config.paths import get_data_subdir
    from PhyAgentOS.skill_runtime import integration
    from PhyAgentOS.skill_runtime.catalog import SkillCatalog

    monkeypatch.setenv("HOME", str(tmp_path))
    gateway = MockGateway()
    env = Env(get_data_subdir("agent"), gateway)
    tid = asyncio.run(_create_task(env))
    iid = asyncio.run(_start_session(env, tid))
    task = env.ops.coordinator.get_task(tid)
    rt = env.runtime
    states = RuntimeStateStore()
    state = RuntimeState(
        skill_name=rt.skill_name, profile=rt.profile, status="running",
        flow_name="test", gateway_url=rt.gateway_url, runtime_instance_id=rt.runtime_instance_id,
        gateway_identity=rt.gateway_identity,
        active_sessions=(iid,), active_task_bindings=(task.binding_id,),
    )
    states.save(state)
    manifest = SimpleNamespace(name=rt.skill_name, version=rt.skill_version, gateway_url=rt.gateway_url)
    monkeypatch.setattr(SkillCatalog, "get", lambda self, name: manifest)
    monkeypatch.setattr(integration, "ForgeToolClient", lambda _: gateway.client())
    cli = CliRunner()
    command = ["skill", "reconcile", rt.skill_name, "--cancel-task", tid, "--wait-seconds", "0.1"]
    before = len(gateway.requests)
    assert cli.invoke(app, command, input="y\n").exit_code != 0
    monkeypatch.setattr(agent_setup, "can_prompt", lambda: True)
    assert cli.invoke(app, command, input="n\n").exit_code != 0
    assert not _posts(gateway, before)
    assert not env.ops.coordinator.get_task(tid).cancellation_requested
    result = cli.invoke(app, command, input="y\n")
    assert result.exit_code != 0 and "unresolved" in result.output, result.output
    assert [p for _, p, _ in _posts(gateway, before)] == [f"/invocations/{iid}/stop"]
    gateway.invocations[iid]["phase"] = "stopped"
    result = cli.invoke(app, command, input="y\n")
    assert result.exit_code == 0, result.output
    assert len(_posts(gateway, before)) == 1
    updated = states.load(rt.skill_name)
    assert not updated.active_task_bindings and not updated.active_sessions
    assert env.ops.coordinator.get_task(tid).status == AgentTaskStatus.CANCELLED
    asyncio.run(env.close())


def test_terminal_retirement_requires_stopped_or_replaced_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from PhyAgentOS.cli.app import app
    from PhyAgentOS.cli.commands import agent_setup
    from PhyAgentOS.config.paths import get_data_subdir

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(agent_setup, "can_prompt", lambda: True)
    env = Env(get_data_subdir("agent"), MockGateway())
    tid = asyncio.run(_create_task(env))
    iid = asyncio.run(_start_session(env, tid))
    rt = env.runtime
    states = RuntimeStateStore()
    state = RuntimeState(
        skill_name=rt.skill_name, profile=rt.profile, status="running",
        flow_name="test", gateway_url=rt.gateway_url, runtime_instance_id=rt.runtime_instance_id,
        gateway_identity=rt.gateway_identity,
    )
    states.save(state)
    command = ["skill", "reconcile", rt.skill_name, "--retire-task", tid]
    cli = CliRunner()
    assert cli.invoke(app, command, input="y\n").exit_code != 0
    assert env.ops.coordinator.store.active().task_id == tid
    states.save(state.with_status("stopped"))
    result = cli.invoke(app, command, input="y\n")
    assert result.exit_code == 0, result.output
    task = env.ops.coordinator.store.get(tid)
    assert task.status == AgentTaskStatus.FAILED
    assert task.execution_records[0].invocation_id == iid and not task.execution_records[0].terminal
    assert len(_posts(env.gateway)) == 1
    asyncio.run(env.close())


async def test_stop_order_and_runtime_replacement_during_cleanup(action_env: Env) -> None:
    env = action_env
    tid = await _create_task(env)
    policy = await _start_session(env, tid)
    benchmark = await _start_session(env, tid)
    start = len(env.gateway.requests)
    coord = env.ops.coordinator
    with pytest.raises(AgentTaskError, match="dependent"):
        await coord.stop_session(tid, policy)

    async def guard() -> None:
        if _posts(env.gateway, start):
            raise AgentTaskError("replacement Runtime")

    coord.control_guard = guard
    await coord.cancel_task(tid)
    env.gateway.invocations[benchmark]["phase"] = "stopped"
    with pytest.raises(AgentTaskError, match="replacement Runtime"):
        await coord.cancel_and_wait(tid, timeout_s=1)
    assert [p for _, p, _ in _posts(env.gateway, start)] == [f"/invocations/{benchmark}/stop"]
    assert env.bindings


async def test_session_preflight_timeout_cannot_orphan_a_task(
    action_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PhyAgentOS.forge.tool_client import ForgeToolAPITimeoutError

    env = action_env
    tid = await _create_task(env)
    original = env.client.get_tool

    async def get_tool(tool_id: str) -> dict[str, Any]:
        if env.ops.coordinator.get_task(tid).execution_records:
            raise ForgeToolAPITimeoutError("GET spec timeout")
        return await original(tool_id)

    monkeypatch.setattr(env.client, "get_tool", get_tool)
    result = await _call(env, "forge_tool_start_session", {
        "task_id": tid, "tool_id": "demo.session", "arguments": {}, "ownership": "task",
    })
    assert result.is_error and not _posts(env.gateway)
    record = env.ops.coordinator.get_task(tid).execution_records[0]
    assert record.status == "failed" and record.rejected_before_dispatch
    assert (await env.ops.coordinator.cancel_task(tid)).status == AgentTaskStatus.CANCELLED
    assert not env.bindings


@pytest.mark.parametrize("kind", ["action", "session"])
async def test_cancel_before_admission_never_dispatches(action_env: Env, kind: str) -> None:
    env = action_env
    tid = await _create_task(env)
    start = _start_session(env, tid) if kind == "session" else _start_demo_action(env, tid)
    operation = asyncio.create_task(start)
    await asyncio.sleep(0)  # Preflight finished, admission is queued.
    assert not _posts(env.gateway)
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation
    assert not _posts(env.gateway)
    task = await env.ops.coordinator.cancel_and_wait(tid)
    assert task.execution_records[0].rejected_before_dispatch
    assert task.status == AgentTaskStatus.CANCELLED and not env.bindings


@pytest.mark.parametrize("kind", ["action", "session"])
@pytest.mark.parametrize("failure", [httpx.PoolTimeout, httpx.ConnectTimeout, httpx.ConnectError])
async def test_unsent_start_releases_task_on_cancel(
    tmp_path: Path, kind: str, failure: type[httpx.TransportError],
) -> None:
    gateway = MockGateway()
    attempts = []

    class NoConnection(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                attempts.append(request.url.path)
                # Fail before HTTPX consumes any request body.
                raise failure("no connection", request=request)
            return gateway.handler(request)

    client = ForgeToolClient("http://gateway.test", transport=NoConnection())
    env = Env(tmp_path, gateway, client=client)
    try:
        tid = await _create_task(env)
        result = await _call(env, f"forge_tool_start_{kind}", {
            "task_id": tid, "tool_id": f"demo.{kind}", "arguments": {},
            **({"ownership": "task"} if kind == "session" else {}),
        })
        assert result.is_error
        assert result.details["remote_state"] == "failed"
        assert result.details["rejected_before_dispatch"]
        assert "unknown" not in result.content[0]["text"]
        task = await env.ops.coordinator.cancel_and_wait(tid, timeout_s=0.1)
        assert task.execution_records[0].rejected_before_dispatch
        assert task.status == AgentTaskStatus.CANCELLED
        assert not env.bindings and not env.sessions and not env.invocations
        assert attempts == [f"/tools/demo.{kind}:invoke"]
        assert not _posts(gateway)
        await _create_task(env)
    finally:
        await env.close()


async def test_cancel_while_waiting_for_connection_never_sends_body(tmp_path: Path) -> None:
    gateway = MockGateway()
    waiting = asyncio.Event()

    class QueuedTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                waiting.set()
                await asyncio.sleep(0.05)
                await request.aread()
            return gateway.handler(request)

    client = ForgeToolClient("http://gateway.test", transport=QueuedTransport())
    env = Env(tmp_path, gateway, client=client)
    try:
        tid = await _create_task(env)
        operation = asyncio.create_task(_start_demo_action(env, tid))
        await asyncio.wait_for(waiting.wait(), 1)
        operation.cancel()
        with pytest.raises(asyncio.CancelledError):
            await operation
        assert not _posts(gateway)
        assert env.ops.coordinator.get_task(tid).execution_records[0].rejected_before_dispatch
    finally:
        await env.close()


@pytest.mark.parametrize("kind", ["action", "session"])
async def test_control_crash_allows_verified_explicit_retry(
    action_env: Env, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    class Crash(BaseException):
        pass

    async def crash(_: str) -> None:
        raise Crash()

    env = action_env
    tid = await _create_task(env)
    iid = (await _start_session(env, tid) if kind == "session"
           else (await _start_demo_action(env, tid)).details["invocation_id"])
    coord = env.ops.coordinator
    start = len(env.gateway.requests)
    method = "stop_session" if kind == "session" else "cancel_invocation"
    monkeypatch.setattr(env.client, method, crash)
    with pytest.raises(Crash):
        await coord.cancel_task(tid)
    resumed = Env(coord.workspace, env.gateway)
    try:
        await resumed.ops.reconcile()
        recovery = resumed.ops.coordinator
        await recovery.cancel_and_wait(tid, timeout_s=0.05, retry_unconfirmed=False)
        env.gateway.invocations[iid]["phase"] = "stopping"
        await recovery.cancel_and_wait(tid, timeout_s=0.05)
        assert not _posts(env.gateway, start)
        env.gateway.invocations[iid]["phase"] = "running"
        task = await recovery.cancel_and_wait(tid, timeout_s=0.05)
        assert task.execution_records[0].control_confirmed
        await coord.cancel_and_wait(tid, timeout_s=0.05)
        assert len(_posts(env.gateway, start)) == 1
    finally:
        await resumed.close()


async def test_concurrent_control_cannot_replay_unconfirmed_stop(
    action_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = action_env
    tid = await _create_task(env)
    await _start_session(env, tid)
    coord = env.ops.coordinator
    other = Env(coord.workspace, env.gateway)
    started, release = asyncio.Event(), asyncio.Event()
    original = env.client.stop_session

    async def delayed(iid: str) -> dict[str, Any]:
        started.set()
        await release.wait()
        return await original(iid)

    monkeypatch.setattr(env.client, "stop_session", delayed)
    before = len(env.gateway.requests)
    first = asyncio.create_task(coord.cancel_task(tid))
    try:
        await asyncio.wait_for(started.wait(), 1)
        await other.ops.coordinator.cancel_and_wait(tid, timeout_s=0.05)
        assert not _posts(env.gateway, before)
    finally:
        release.set()
        await first
        await other.close()
    assert len(_posts(env.gateway, before)) == 1


@pytest.mark.parametrize("kind", ["action", "session"])
async def test_first_control_precedes_slow_target_status(
    action_env: Env, monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    env = action_env
    tid = await _create_task(env)
    if kind == "action":
        iid = (await _start_demo_action(env, tid)).details["invocation_id"]
        verb, terminal = "cancel", "cancelled"
    else:
        iid = await _start_session(env, tid)
        verb, terminal = "stop", "stopped"
    before = len(env.gateway.requests)
    original = env.client.invocation_status
    seen = []

    async def slow(target: str) -> dict[str, Any]:
        seen.append((target, len(_posts(env.gateway, before))))
        await asyncio.sleep(1)
        return await original(target)

    monkeypatch.setattr(env.client, "invocation_status", slow)
    coord = env.ops.coordinator
    task = await coord.cancel_and_wait(tid, timeout_s=0.1)
    assert seen == [(iid, 1)]
    assert task.status == AgentTaskStatus.CANCELLING and env.bindings
    assert task.execution_records[0].control_confirmed
    monkeypatch.setattr(env.client, "invocation_status", original)
    env.gateway.invocations[iid]["phase"] = terminal
    task = await coord.cancel_and_wait(tid, timeout_s=0.1)
    assert task.status == AgentTaskStatus.CANCELLED and not env.bindings
    assert [p for _, p, _ in _posts(env.gateway, before)] == [f"/invocations/{iid}/{verb}"]


async def test_slow_policy_does_not_starve_benchmark_stop(
    action_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = action_env
    tid = await _create_task(env)
    policy = await _start_session(env, tid)
    benchmark = await _start_session(env, tid)
    original = env.client.invocation_status
    reads = []

    async def slow(iid: str) -> dict[str, Any]:
        reads.append(iid)
        if iid == policy:
            await asyncio.sleep(2)
        return await original(iid)

    monkeypatch.setattr(env.client, "invocation_status", slow)
    before = len(env.gateway.requests)
    await env.ops.coordinator.cancel_and_wait(tid, timeout_s=0.1)
    assert reads == [benchmark]
    assert [p for _, p, _ in _posts(env.gateway, before)] == [f"/invocations/{benchmark}/stop"]


@pytest.mark.parametrize("with_session", [False, True])
async def test_runtime_release_failure_is_visible_and_recoverable(
    action_env: Env, with_session: bool
) -> None:
    from PhyAgentOS.agent_host.tool_policy import ToolPolicy

    class Sticky(set):
        def discard(self, value: str) -> None:
            raise OSError("disk full")

    env = action_env
    tid = await _create_task(env)
    if with_session:
        iid = await _start_session(env, tid)
        env.gateway.invocations[iid]["phase"] = "stopped"
    coord = env.ops.coordinator
    coord.runtime_task_binding_ids = Sticky(env.bindings)
    policy = ToolPolicy(None, conversation_id="conversation_test")
    policy._forge_operations = env.ops
    warning = await policy.cancel_owned_task(reason="user_requested", timeout_s=1)
    assert warning and "disk full" in warning and "--cancel-task" in warning
    report = await coord.reconcile_task(tid)
    assert report.unresolved and not report.released_bindings
    coord.runtime_task_binding_ids = env.bindings
    assert not await policy.cancel_owned_task(reason="user_requested", timeout_s=1)
    assert not env.bindings
