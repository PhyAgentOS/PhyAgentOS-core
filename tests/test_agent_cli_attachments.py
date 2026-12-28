"""Single-message CLI image attachments reach the model in argument order."""

import base64
from unittest.mock import AsyncMock

import pytest
from typer.testing import CliRunner

from PhyAgentOS.cli.commands import app
from PhyAgentOS.config.loader import save_config
from PhyAgentOS.config.schema import Config
from PhyAgentOS.providers.base import LLMResponse
from PhyAgentOS.providers.openai_codex_provider import OpenAICodexProvider

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAwMCAO+aT7sAAAAASUVORK5CYII="
)
GIF = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"


@pytest.fixture
def cli_config(tmp_path, monkeypatch):
    monkeypatch.setattr("PhyAgentOS.config.loader._current_config_path", None)
    config = Config()
    config.agents.defaults.provider = "openai"
    config.agents.defaults.model = "gpt-4o"
    config.agents.defaults.workspace = str(tmp_path / "workspace")
    config.agents.evolution.enabled = False
    config.providers.openai.api_key = "test-key"
    config.tools.restrict_to_workspace = True
    config.workspace_path.mkdir()
    config_path = tmp_path / "config.json"
    save_config(config, config_path)
    return config, ["agent", "-c", str(config_path), "--no-markdown"]


def test_agent_sends_attachments_in_argument_order(cli_config, monkeypatch):
    config, args = cli_config
    first = config.workspace_path / "view one.png"
    second = config.workspace_path / "view two.gif"
    first.write_bytes(base64.b64decode(PNG))
    second.write_bytes(base64.b64decode(GIF))
    provider = OpenAICodexProvider()
    chat = AsyncMock(return_value=LLMResponse("ok"))
    monkeypatch.setattr(provider, "chat_with_retry", chat)
    monkeypatch.setattr("PhyAgentOS.cli.commands._make_provider", lambda _config: provider)

    result = CliRunner().invoke(
        app, [*args, "-m", "Compare these two views", "--attach-image", str(first),
              "--attach-image", str(second)],
    )

    assert result.exit_code == 0, result.output
    assert chat.await_count == 1
    message = chat.call_args.kwargs["messages"][-1]
    assert message["role"] == "user"
    assert [part["image_url"]["url"] for part in message["content"] if part["type"] == "image_url"] == [
        f"data:image/png;base64,{PNG}",
        f"data:image/gif;base64,{GIF}",
    ]
    assert message["content"][-1] == {"type": "text", "text": "Compare these two views"}


def test_agent_requires_message_with_attachments(tmp_path):
    image = tmp_path / "view.png"
    image.write_bytes(base64.b64decode(PNG))

    result = CliRunner().invoke(app, ["agent", "--attach-image", str(image)])

    assert result.exit_code == 2
    assert "requires --message" in result.output


def test_agent_rejects_non_image_attachment(cli_config):
    config, args = cli_config
    image = config.workspace_path / "not-an-image.png"
    image.write_text("not an image", encoding="utf-8")

    result = CliRunner().invoke(app, [*args, "-m", "Inspect", "--attach-image", str(image)])

    assert result.exit_code == 2
    assert "Expected a PNG, JPEG, GIF or WebP image" in result.output


def test_agent_rejects_attachment_symlink_outside_workspace(cli_config, tmp_path):
    config, args = cli_config
    outside = tmp_path / "outside.png"
    outside.write_bytes(base64.b64decode(PNG))
    link = config.workspace_path / "link.png"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symbolic links are unavailable")

    result = CliRunner().invoke(app, [*args, "-m", "Inspect", "--attach-image", str(link)])

    assert result.exit_code == 2
    assert "Image is outside the workspace" in result.output
