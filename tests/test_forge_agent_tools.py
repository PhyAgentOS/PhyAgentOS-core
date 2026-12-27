from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.forge.agent_tools import ForgeQueryTools
from PhyAgentOS.forge.tool_client import ForgeToolClient


def _query_spec() -> dict[str, Any]:
    return {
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


def _action_spec() -> dict[str, Any]:
    return {
        "tool_id": "sim.move_joint",
        "endpoint_id": "sim.robot",
        "operation": "move_joint",
        "semantics": "action",
        "description": "Move one joint.",
        "input_schema": {"type": "object", "properties": {}},
    }


def _gateway(
    *,
    fail: Exception | None = None,
    error_response: httpx.Response | None = None,
    fail_post_only: bool = False,
) -> tuple[ForgeToolClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if error_response is not None:
            return error_response
        if fail is not None and (not fail_post_only or request.method == "POST"):
            raise fail
        if request.method == "GET" and request.url.path == "/tools":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "data": {"tools": [_query_spec(), _action_spec()]},
                },
            )
        if request.method == "GET" and request.url.path == "/tools/sim.get_robot_info":
            return httpx.Response(200, json={"ok": True, "data": _query_spec()})
        if request.method == "GET" and request.url.path == "/tools/sim.move_joint":
            return httpx.Response(200, json={"ok": True, "data": _action_spec()})
        if (
            request.method == "POST"
            and request.url.path == "/tools/sim.robot/get_robot_info:invoke"
        ):
            payload = json.loads(request.content)
            assert payload["arguments"] == {"detail": True}
            assert payload["caller_id"] == "paos:test"
            assert payload["timeout_ms"] == 123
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

    return (
        ForgeToolClient("http://gateway.test", transport=httpx.MockTransport(handler)),
        requests,
    )


@pytest.mark.asyncio
async def test_discovers_only_query_tools_and_builds_model_declarations() -> None:
    client, _ = _gateway()
    tools = ForgeQueryTools(client)
    try:
        discovered = await tools.discover()
    finally:
        await client.close()

    assert [tool.tool_id for tool in discovered] == ["sim.get_robot_info"]
    assert discovered[0].name == "forge_query_sim_get_robot_info"
    assert discovered[0].description.startswith("Read the current robot")
    assert discovered[0].declaration()["parameters"]["type"] == "object"
    assert tools.get(discovered[0].name) == discovered[0]


@pytest.mark.asyncio
async def test_invoke_query_renders_model_content_and_keeps_structured_facts() -> None:
    client, requests = _gateway()
    tools = ForgeQueryTools(client, timeout_ms=123)
    try:
        tool = (await tools.discover())[0]
        result = await tools.invoke(
            tool,
            {"detail": True},
            caller_id="paos:test",
        )
    finally:
        await client.close()

    assert result.is_error is False
    assert "sim.get_robot_info completed" in result.content[0]["text"]
    assert '"name": "piper"' in result.content[0]["text"]
    assert result.details["semantics"] == "query"
    assert result.details["outcome"] == "completed"
    assert result.details["result_status"] == "succeeded"
    assert result.details["data"]["response"]["result"]["outputs"]["dof"] == 7
    assert [request.method for request in requests] == ["GET", "GET", "POST"]


@pytest.mark.asyncio
async def test_timeout_is_reported_as_unknown_and_not_retried() -> None:
    request = httpx.Request("POST", "http://gateway.test/tools/sim.robot/get_robot_info:invoke")
    client, requests = _gateway(
        fail=httpx.ReadTimeout("no reply", request=request), fail_post_only=True
    )
    tools = ForgeQueryTools(client)
    try:
        tool = (await tools.discover())[0]
        result = await tools.invoke(tool, {"detail": True}, caller_id="paos:test")
    finally:
        await client.close()

    assert result.is_error is True
    assert "remote state is unknown" in result.content[0]["text"]
    assert "not retried" in result.content[0]["text"]
    assert result.details["error"] == "timeout"
    assert [request.method for request in requests] == ["GET", "GET", "POST"]


@pytest.mark.asyncio
async def test_gateway_error_keeps_status_code_and_retryable_flag() -> None:
    from PhyAgentOS.forge.agent_tools import ForgeQueryTool

    client, _ = _gateway(
        error_response=httpx.Response(
            503,
            json={
                "ok": False,
                "msg": "endpoint unavailable",
                "error": {
                    "code": "FORGE_TOOL_ENDPOINT_UNAVAILABLE",
                    "message": "endpoint unavailable",
                    "retryable": True,
                },
            },
        )
    )
    tools = ForgeQueryTools(client)
    try:
        result = await tools.invoke(
            ForgeQueryTool(
                name="forge_query_sim_get_robot_info",
                tool_id="sim.get_robot_info",
                description="Read the current robot.",
                parameters={},
            ),
            {},
            caller_id="paos:test",
        )
    finally:
        await client.close()

    assert result.is_error is True
    assert result.details["error"] == "gateway_error"
    assert result.details["status_code"] == 503
    assert result.details["error_code"] == "FORGE_TOOL_ENDPOINT_UNAVAILABLE"
    assert result.details["retryable"] is True


@pytest.mark.asyncio
async def test_explicit_action_tool_is_not_invoked_as_a_query() -> None:
    from PhyAgentOS.forge.agent_tools import ForgeQueryTool

    client, requests = _gateway()
    tools = ForgeQueryTools(client, tool_ids=["sim.move_joint"])
    try:
        assert await tools.discover() == []
        action_tool = ForgeQueryTool(
            name="forge_query_sim_move_joint",
            tool_id="sim.move_joint",
            description="Move one joint.",
            parameters={},
        )
        result = await tools.invoke(action_tool, {}, caller_id="paos:test")
    finally:
        await client.close()

    assert result.is_error is True
    assert "not a Query" in result.content[0]["text"]
    assert result.details["error"] == "gateway_error"
    assert [request.method for request in requests] == ["GET", "GET"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "outcome", "result_status"),
    [
        ({"outcome": "unknown", "result": {"status": "unknown"}}, "unknown", "unknown"),
        ({"outcome": "failed", "result": {"status": "failed"}}, "failed", "failed"),
        ({"outcome": "completed", "result": {"status": "failed"}}, "completed", "failed"),
        ({"outcome": "completed"}, "completed", None),
    ],
)
async def test_non_success_domain_envelope_is_a_structured_error(
    response: dict[str, Any], outcome: Any, result_status: Any
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/tools":
            return httpx.Response(200, json={"ok": True, "data": {"tools": [_query_spec()]}})
        if request.method == "GET" and request.url.path == "/tools/sim.get_robot_info":
            return httpx.Response(200, json={"ok": True, "data": _query_spec()})
        if (
            request.method == "POST"
            and request.url.path == "/tools/sim.robot/get_robot_info:invoke"
        ):
            return httpx.Response(
                200,
                json={"ok": True, "data": {"response": response}},
            )
        return httpx.Response(404, json={"ok": False, "msg": "not found"})

    client = ForgeToolClient("http://gateway.test", transport=httpx.MockTransport(handler))
    tools = ForgeQueryTools(client)
    try:
        tool = (await tools.discover())[0]
        result = await tools.invoke(tool, {"detail": True}, caller_id="paos:test")
    finally:
        await client.close()

    assert result.is_error is True
    assert "did not complete successfully" in result.content[0]["text"]
    assert "Do not treat HTTP success" in result.content[0]["text"]
    assert result.details["error"] == "query_not_successful"
    assert result.details["outcome"] == outcome
    assert result.details["result_status"] == result_status


@pytest.mark.asyncio
async def test_exposes_only_the_first_query_tool() -> None:
    second = {
        **_query_spec(),
        "tool_id": "sim.get_second_info",
        "operation": "get_second_info",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/tools":
            return httpx.Response(
                200,
                json={"ok": True, "data": {"tools": [_query_spec(), second]}},
            )
        return httpx.Response(404, json={"ok": False, "msg": "not found"})

    client = ForgeToolClient("http://gateway.test", transport=httpx.MockTransport(handler))
    tools = ForgeQueryTools(client, limit=1)
    try:
        discovered = await tools.discover()
    finally:
        await client.close()

    assert [tool.tool_id for tool in discovered] == ["sim.get_robot_info"]
    assert tools.get("forge_query_sim_get_second_info") is None
