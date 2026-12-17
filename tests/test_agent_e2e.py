from __future__ import annotations

import base64
import json
import shutil
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host import AgentHost, ConversationStore, ModelConfig
from PhyAgentOS.agent_host.worker import SubprocessCoreTransport
from PhyAgentOS.forge.tool_client import ForgeToolClient

NODE = shutil.which("node")
WORKER = (
    Path(__file__).parents[1]
    / "PhyAgentOS"
    / "agent_core"
    / "dist"
    / "worker.mjs"
)
pytestmark = pytest.mark.skipif(
    NODE is None or not WORKER.is_file(),
    reason="agent_core is not built or Node.js is unavailable",
)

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


class GatewayHandler(BaseHTTPRequestHandler):
    requests: list[tuple[str, str, dict]] = []
    query_response: dict = {
        "outcome": "completed",
        "result": {"status": "succeeded", "outputs": {"name": "piper", "dof": 7}},
    }

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.requests.append(("GET", self.path, {}))
        if self.path == "/tools":
            self._json(200, {"ok": True, "data": {"tools": [QUERY_SPEC]}})
            return
        if self.path == "/tools/sim.get_robot_info":
            self._json(200, {"ok": True, "data": QUERY_SPEC})
            return
        if self.path == "/tools/sim.get_robot_info/context":
            self._json(200, {"ok": True, "data": {"ready": True}})
            return
        self._json(404, {"ok": False, "msg": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        self.requests.append(("POST", self.path, payload))
        if self.path == "/tools/sim.robot/get_robot_info:invoke":
            assert payload["arguments"] == {"detail": True}
            assert payload["caller_id"].startswith("paos:agent:")
            self._json(
                200,
                {"ok": True, "data": {"response": self.query_response}},
            )
            return
        self._json(404, {"ok": False, "msg": "not found"})


@contextmanager
def gateway(
    query_response: dict | None = None,
) -> Iterator[tuple[str, GatewayHandler]]:
    namespace = {"requests": []}
    if query_response is not None:
        namespace["query_response"] = query_response
    handler = type("RecordingGatewayHandler", (GatewayHandler,), namespace)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


async def _factory() -> SubprocessCoreTransport:
    return await SubprocessCoreTransport.start([NODE or "node", str(WORKER)])


@pytest.mark.asyncio
async def test_real_core_restart_reopens_host_history(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "history")
    host = await AgentHost.create(
        store=store,
        conversation_id="restart",
        model=ModelConfig(
            provider="fake",
            model="fake",
            fake_responses=({"text": "ok"},),
        ),
        transport_factory=_factory,
    )
    try:
        first = await host.submit("one")
        assert first.ok, first.error
        pid_before = host.core_pid
        assert pid_before is not None
        await host.restart_core()
        pid_after = host.core_pid
        assert pid_after is not None
        assert pid_after != pid_before
        second = await host.submit("two")
        assert second.ok, second.error
    finally:
        await host.close()

    saved = store.load("restart")
    assert [message["role"] for message in saved.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert saved.messages[-2]["content"][0]["text"] == "two"


@pytest.mark.asyncio
async def test_real_core_accepts_image_tool_result_and_persists_it(tmp_path: Path) -> None:
    image_path = tmp_path / "frame.png"
    payload = b"\x89PNG\r\n\x1a\nframe"
    image_path.write_bytes(payload)
    store = ConversationStore(tmp_path / "history")
    model = ModelConfig(
        provider="fake",
        model="fake",
        fake_responses=(
            {
                "toolCalls": [
                    {
                        "id": "call-image",
                        "name": "image",
                        "arguments": {
                            "mode": "vision",
                            "image_path": str(image_path),
                            "text": "what is in the frame?",
                        },
                    }
                ]
            },
            {"text": "I see the frame."},
        ),
    )
    host = await AgentHost.create(
        store=store,
        conversation_id="image-e2e",
        model=model,
        transport_factory=_factory,
    )
    try:
        result = await host.submit("look at the frame")
    finally:
        await host.close()

    assert result.ok, result.error
    assert result.text == "I see the frame."
    saved = store.load("image-e2e")
    tool_result = next(
        message for message in saved.messages if message["role"] == "toolResult"
    )
    assert tool_result["toolName"] == "image"
    assert tool_result["isError"] is False
    image_block = tool_result["content"][1]
    assert image_block["type"] == "image"
    assert image_block["mimeType"] == "image/png"
    assert base64.b64decode(image_block["data"]) == payload


@pytest.mark.asyncio
async def test_paos_agent_completes_one_real_read_only_forge_query(tmp_path: Path) -> None:
    with gateway() as (url, handler):
        store = ConversationStore(tmp_path / "history")
        model = ModelConfig(
            provider="fake",
            model="fake",
            fake_responses=(
                {
                    "toolCalls": [
                        {
                            "id": "call-e2e",
                            "name": "forge_query_sim_get_robot_info",
                            "arguments": {"detail": True},
                        }
                    ]
                },
                {"text": "The robot is a piper with 6 joints."},
            ),
        )
        state_store = SimpleNamespace(
            load=lambda name: SimpleNamespace(
                status="running", runtime_instance_id="runtime-e2e"
            )
        )
        active_runtime = SimpleNamespace(
            skill_name="robot-control-sim",
            runtime_instance_id="runtime-e2e",
            client=ForgeToolClient(url),
        )
        host = await AgentHost.create(
            store=store,
            conversation_id="e2e",
            model=model,
            active_runtime=active_runtime,
            state_store=state_store,
            transport_factory=_factory,
        )
        try:
            result = await host.submit("what robot is in the simulation?")
        finally:
            await host.close()

        assert result.ok, result.error
        assert result.text == "The robot is a piper with 6 joints."
        assert any(
            method == "POST" and path == "/tools/sim.robot/get_robot_info:invoke"
            for method, path, _ in handler.requests
        )
        conversation_id = host.conversation_id
        saved = store.load(conversation_id)
        assert [message["role"] for message in saved.messages] == [
            "user",
            "assistant",
            "toolResult",
            "assistant",
        ]
        assert saved.messages[2]["toolName"] == "forge_query_sim_get_robot_info"
        assert saved.messages[2]["isError"] is False

        restored_host = await AgentHost.create(
            store=store,
            conversation_id=conversation_id,
            model=ModelConfig(
                provider="fake",
                model="fake",
                fake_responses=({"text": "history restored"},),
            ),
            active_runtime=SimpleNamespace(
                skill_name="robot-control-sim",
                runtime_instance_id="runtime-e2e",
                client=ForgeToolClient(url),
            ),
            state_store=state_store,
            transport_factory=_factory,
        )
        try:
            restored = await restored_host.submit("what did we just check?")
        finally:
            await restored_host.close()
        assert restored.ok, restored.error
        assert restored.text == "history restored"
        assert [message["role"] for message in restored_host.conversation.messages] == [
            "user",
            "assistant",
            "toolResult",
            "assistant",
            "user",
            "assistant",
        ]


@pytest.mark.asyncio
async def test_unknown_query_outcome_reaches_the_host_as_a_structured_error(
    tmp_path: Path,
) -> None:
    with gateway(
        query_response={"outcome": "unknown", "result": {"status": "unknown"}}
    ) as (url, _handler):
        store = ConversationStore(tmp_path / "history")
        state_store = SimpleNamespace(
            load=lambda name: SimpleNamespace(
                status="running", runtime_instance_id="runtime-e2e"
            )
        )
        host = await AgentHost.create(
            store=store,
            conversation_id="e2e-unknown",
            model=ModelConfig(
                provider="fake",
                model="fake",
                fake_responses=(
                    {
                        "toolCalls": [
                            {
                                "id": "call-e2e",
                                "name": "forge_query_sim_get_robot_info",
                                "arguments": {"detail": True},
                            }
                        ]
                    },
                    {"text": "the query result is unknown"},
                ),
            ),
            active_runtime=SimpleNamespace(
                skill_name="robot-control-sim",
                runtime_instance_id="runtime-e2e",
                client=ForgeToolClient(url),
            ),
            state_store=state_store,
            transport_factory=_factory,
        )
        try:
            result = await host.submit("what robot?")
        finally:
            await host.close()

    assert result.ok, result.error
    saved = store.load("e2e-unknown")
    tool_result = next(
        message for message in saved.messages if message["role"] == "toolResult"
    )
    assert tool_result["isError"] is True
    assert tool_result["details"]["error"] == "query_not_successful"
    assert tool_result["details"]["outcome"] == "unknown"
    assert "Do not treat HTTP success" in tool_result["content"][0]["text"]


@pytest.mark.asyncio
async def test_real_core_compacts_old_history_and_persists_summary(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "history")
    conversation = store.create("compact-e2e")
    old_text = "A" * 2000
    conversation.append(
        {
            "role": "user",
            "content": [{"type": "text", "text": old_text}],
            "timestamp": 1,
        }
    )
    conversation.append(
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "old reply"}],
            "stopReason": "stop",
            "timestamp": 2,
        }
    )
    conversation.append(
        {
            "role": "user",
            "content": [{"type": "text", "text": "recent note"}],
            "timestamp": 3,
        }
    )
    store.save(conversation)
    model = ModelConfig(
        provider="fake",
        model="fake",
        context_window=1000,
        reserve_tokens=500,
        keep_recent_tokens=2,
        fake_responses=({"text": "summary text"}, {"text": "final answer"}),
    )
    host = await AgentHost.create(
        store=store,
        conversation_id="compact-e2e",
        model=model,
        transport_factory=_factory,
    )
    try:
        result = await host.submit("next")
    finally:
        await host.close()

    assert result.ok, result.error
    assert result.text == "final answer"
    saved = store.load("compact-e2e")
    assert [message["role"] for message in saved.messages] == [
        "compactionSummary",
        "user",
        "user",
        "assistant",
    ]
    assert saved.messages[0]["summary"] == "summary text"
    assert isinstance(saved.messages[0]["tokensBefore"], (int, float))
    assert old_text not in json.dumps(saved.messages)
    assert saved.messages[1]["content"][0]["text"] == "recent note"
    assert saved.messages[2]["content"][0]["text"] == "next"
    assert saved.messages[-1]["content"][0]["text"] == "final answer"
