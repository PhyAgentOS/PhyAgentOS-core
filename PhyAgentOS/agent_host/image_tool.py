"""Host-side image loader for multimodal model conversations."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from PhyAgentOS.agent_host.protocol import text_content
from PhyAgentOS.forge.agent_tools import ForgeToolResult

IMAGE_TOOL_NAME = "image"

_EXTENSION_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def image_tool_declaration() -> dict[str, Any]:
    """Return the model declaration for the built-in image inspection tool."""
    return {
        "name": IMAGE_TOOL_NAME,
        "description": (
            "Load a local image file and attach it to the conversation so you can "
            "inspect it directly. Use mode='vision' with image_path (for example the "
            "image_path returned by a camera query); pass text with the question or "
            "focus for what to inspect in the image."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["vision"],
                    "description": "Image inspection mode. Only 'vision' is supported.",
                },
                "text": {
                    "type": "string",
                    "description": (
                        "Optional question or focus describing what to inspect in the "
                        "image."
                    ),
                },
                "image_path": {
                    "type": "string",
                    "description": "Absolute path to a local image file.",
                },
            },
            "required": ["image_path"],
            "additionalProperties": False,
        },
    }


def _error(code: str, message: str, **details: Any) -> ForgeToolResult:
    return ForgeToolResult(
        content=text_content(message),
        is_error=True,
        details={"tool": IMAGE_TOOL_NAME, "error": code, **details},
    )


def execute_image_tool(arguments: dict[str, Any]) -> ForgeToolResult:
    """Read one local image and return a tool result containing an image block."""
    if not isinstance(arguments, dict):
        return _error("invalid_arguments", "image tool arguments must be a JSON object.")
    mode = arguments.get("mode") or "vision"
    if mode != "vision":
        return _error("invalid_arguments", "image tool supports only mode='vision'.")
    image_path = arguments.get("image_path")
    if not isinstance(image_path, str) or not image_path.strip():
        return _error("invalid_arguments", "image_path is required.")
    text = arguments.get("text") or ""
    path = Path(image_path.strip()).expanduser()
    try:
        if not path.exists():
            return _error("image_not_found", f"Image file not found: {path}")
        mime_type = _EXTENSION_MIME_TYPES.get(path.suffix.lower())
        if mime_type is None:
            return _error(
                "unsupported_image_type",
                f"Unsupported image format: {path.suffix or '(none)'}. "
                f"Supported formats: {', '.join(sorted(_EXTENSION_MIME_TYPES))}.",
            )
        raw = path.read_bytes()
    except OSError as error:
        return _error("io_error", f"Could not read image file {path}: {error}")

    encoded = base64.b64encode(raw).decode("ascii")
    note = f"Image loaded from {path} ({mime_type})."
    if isinstance(text, str) and text.strip():
        note += "\n" + text.strip()
    return ForgeToolResult(
        content=[
            {"type": "text", "text": note},
            {"type": "image", "data": encoded, "mimeType": mime_type},
        ],
        is_error=False,
        details={
            "tool": IMAGE_TOOL_NAME,
            "image_path": str(path),
            "mime_type": mime_type,
        },
    )


__all__ = [
    "IMAGE_TOOL_NAME",
    "execute_image_tool",
    "image_tool_declaration",
]
