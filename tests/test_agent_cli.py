from __future__ import annotations

import json
import shutil
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from typer.testing import CliRunner

from PhyAgentOS.cli.app import app
from PhyAgentOS.cli.commands import agent_setup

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
def test_paos_agent_uses_the_fake_model_for_a_normal_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    result = CliRunner().invoke(
        app,
        [
            "agent",
            "--provider",
            "fake",
            "--fake-response",
            "fake hello",
            "--conversation",
            "cli-smoke",
            "--message",
            "hi",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "fake hello" in result.output
    saved = tmp_path / ".PhyAgentOS" / "agent" / "conversations" / "cli-smoke.json"
    assert saved.is_file()


def test_message_without_credentials_exits_with_setup_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(agent_setup, "can_prompt", lambda: True)

    result = CliRunner().invoke(app, ["agent", "-m", "hello"])

    assert result.exit_code == 1
    assert "paos setup" in result.stderr
    assert not (tmp_path / ".PhyAgentOS").exists()


@requires_core
def test_first_interactive_turn_and_next_command_use_saved_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(agent_setup, "can_prompt", lambda: True)
    chat_lines = iter(("first turn", "/exit"))
    monkeypatch.setattr("builtins.input", lambda _: next(chat_lines))
    config_path = tmp_path / ".PhyAgentOS" / "config.json"
    config_path.parent.mkdir()
    config_path.write_text('{"resourceRegistry": {"url": "https://registry.example"}}')
    requests = []

    class ModelEndpoint(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers.get("Authorization"), request["model"]))
            chunk = {
                "id": "mock-chunk",
                "object": "chat.completion.chunk",
                "choices": [
                    {"index": 0, "delta": {"content": "configured reply"}, "finish_reason": "stop"}
                ],
            }
            payload = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), ModelEndpoint) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            runner = CliRunner()
            first = runner.invoke(
                app,
                ["agent"],
                input=f"4\n{url}\nmock-model\nkey\nmock-secret\n",
            )
            second = runner.invoke(app, ["agent", "-m", "second turn"])
            different_endpoint = runner.invoke(
                app, ["agent", "--base-url", "https://other.example/v1", "-m", "hello"]
            )
        finally:
            server.shutdown()
            thread.join(timeout=2)

    assert first.exit_code == 0, (first.output, first.exception)
    assert "PAOS Agent setup" in first.output
    assert "configured reply" in first.output
    assert "mock-secret" not in first.output
    assert second.exit_code == 0, second.output
    assert "configured reply" in second.output
    assert "PAOS Agent setup" not in second.output
    assert different_endpoint.exit_code == 1
    assert "paos setup" in different_endpoint.stderr
    assert requests == [("/v1/chat/completions", "Bearer mock-secret", "mock-model")] * 2
    assert "mock-secret" not in config_path.read_text()
    assert json.loads(config_path.read_text())["resourceRegistry"]["url"] == "https://registry.example"
    auth_path = config_path.parent / "agent" / "auth.json"
    assert stat.S_IMODE(auth_path.stat().st_mode) == 0o600


def test_setup_selects_a_provider_preset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    monkeypatch.setattr(agent_setup, "can_prompt", lambda: True)

    result = CliRunner().invoke(app, ["setup"], input="2\n\n\n\n")

    assert result.exit_code == 0, (result.output, result.exception)
    assert "OpenAI" in result.output
    config = json.loads((tmp_path / ".PhyAgentOS" / "config.json").read_text())
    model = config["agentHost"]["model"]
    assert model["baseUrl"] == "https://api.openai.com/v1"
    assert model["model"] == "gpt-4o-mini"
    assert model["apiKeyEnv"] == "OPENAI_API_KEY"
