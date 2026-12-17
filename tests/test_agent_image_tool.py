from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host import ToolPolicy
from PhyAgentOS.agent_host.image_tool import IMAGE_TOOL_NAME, execute_image_tool


def write_png(path: Path, payload: bytes = b"\x89PNG\r\n\x1a\nframe") -> Path:
    path.write_bytes(payload)
    return path


def test_image_tool_returns_text_and_image_block(tmp_path: Path) -> None:
    payload = b"\x89PNG\r\n\x1a\nfake-frame"
    image_path = write_png(tmp_path / "frame.png", payload)

    result = execute_image_tool(
        {"mode": "vision", "image_path": str(image_path), "text": "where is the bowl?"}
    )

    assert result.is_error is False
    assert result.content[0]["type"] == "text"
    assert "where is the bowl?" in result.content[0]["text"]
    assert result.content[1] == {
        "type": "image",
        "data": base64.b64encode(payload).decode("ascii"),
        "mimeType": "image/png",
    }
    assert result.details == {
        "tool": IMAGE_TOOL_NAME,
        "image_path": str(image_path),
        "mime_type": "image/png",
    }


def test_image_tool_reports_invalid_inputs(tmp_path: Path) -> None:
    missing = execute_image_tool({"image_path": str(tmp_path / "missing.png")})
    assert missing.is_error is True
    assert missing.details["error"] == "image_not_found"

    text_file = tmp_path / "notes.txt"
    text_file.write_text("not an image", encoding="utf-8")
    unsupported = execute_image_tool({"image_path": str(text_file)})
    assert unsupported.details["error"] == "unsupported_image_type"

    image_path = write_png(tmp_path / "frame.jpg")
    bad_mode = execute_image_tool({"mode": "display", "image_path": str(image_path)})
    assert bad_mode.details["error"] == "invalid_arguments"

    no_path = execute_image_tool({"image_path": ""})
    assert no_path.details["error"] == "invalid_arguments"


def test_tool_policy_declares_and_dispatches_image_tool(tmp_path: Path) -> None:
    image_path = write_png(tmp_path / "frame.png")
    policy = ToolPolicy()
    declarations = {item["name"] for item in policy.declarations}
    assert IMAGE_TOOL_NAME in declarations
    assert policy.has_tool(IMAGE_TOOL_NAME) is True
    result = asyncio.run(
        policy.execute(
            IMAGE_TOOL_NAME,
            {"image_path": str(image_path)},
            caller_id="paos:test",
        )
    )
    assert result.is_error is False
    assert result.content[1]["type"] == "image"
