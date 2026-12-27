"""Host-side model selection and prompt defaults for the PAOS agent."""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Sequence

DEFAULT_SYSTEM_PROMPT = (
    "You are the built-in PhyAgentOS (PAOS) assistant. PAOS is a robotics agent "
    "operating system. Forge is its execution layer: an installed Skill bundle "
    "can be started as a managed Skill runtime, and that runtime's Forge Gateway "
    "exposes read-only Queries and, only with task-bound tools and Host approval, "
    "Actions and Sessions. A Skill is an installed bundle; a runtime is one "
    "started profile of that Skill. No active runtime or missing tool means the "
    "capability is not active in this conversation, not that PAOS, Forge, or "
    "Skills do not exist. Use only tools declared here and the Host-provided "
    "PAOS Forge/Skill context to know what is active. Say a capability is "
    "unavailable rather than denying the product. Never claim a physical action "
    "or session started or completed unless a tool result says so; admission, "
    "acceptance, and timeouts are not completion.\n\n"
    "For questions about your skills or capabilities, lead with PAOS, Forge, "
    "and the Skills this conversation can use. Explain what is ready to use "
    "and what requires an installed Skill or a running profile. Reply in the "
    "user's language and mention general assistant abilities only if asked."
)

MODEL_INPUT_MODALITIES = ("text", "image")
DEFAULT_MODEL_INPUT_MODALITIES = ("text", "image")


@dataclass(frozen=True)
class ModelConfig:
    """One model selected by the Host and resolved by the Core process."""

    provider: str = "openai-compatible"
    model: str = "deepseek-chat"
    base_url: str = "https://api.deepseek.com/v1"
    api_key_env: str | None = "DEEPSEEK_API_KEY"
    temperature: float | None = None
    max_tokens: int | None = None
    context_window: int | None = 1048576
    reserve_tokens: int | None = 248576
    keep_recent_tokens: int | None = None
    reasoning: bool | None = None
    thinking_level: str | None = None
    input: tuple[str, ...] | None = None
    fake_responses: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    def to_wire(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "provider": self.provider,
            "model": self.model,
            "baseUrl": self.base_url,
        }
        if self.api_key_env is not None:
            payload["apiKeyEnv"] = self.api_key_env
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.max_tokens is not None:
            payload["maxTokens"] = self.max_tokens
        if self.context_window is not None:
            payload["contextWindow"] = self.context_window
        if self.reserve_tokens is not None:
            payload["reserveTokens"] = self.reserve_tokens
        if self.keep_recent_tokens is not None:
            payload["keepRecentTokens"] = self.keep_recent_tokens
        if self.reasoning is not None:
            payload["reasoning"] = self.reasoning
        if self.thinking_level is not None:
            payload["thinkingLevel"] = self.thinking_level
        if self.input is not None:
            payload["input"] = list(self.input)
        if self.fake_responses:
            payload["fakeResponses"] = list(self.fake_responses)
        return payload


def normalize_model_input_modalities(
    values: Sequence[str] | None,
) -> tuple[str, ...] | None:
    """Validate and deduplicate model input modalities while preserving order."""
    if values is None:
        return None
    if isinstance(values, (str, bytes)):
        raise ValueError("model input modalities must be a list of values")
    normalized: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("model input modalities must be strings")
        token = value.strip().lower()
        if token not in MODEL_INPUT_MODALITIES:
            raise ValueError(
                f"unsupported model input modality {value!r}; expected 'text' or 'image'"
            )
        if token not in normalized:
            normalized.append(token)
    if not normalized:
        raise ValueError("model input modalities must not be empty")
    return tuple(normalized)


def _normalize_probe_modalities(values: Any) -> tuple[str, ...] | None:
    if not isinstance(values, (list, tuple)):
        return None
    tokens = {
        item.strip().lower() for item in values if isinstance(item, str)
    }
    if tokens & {"image", "images", "vision", "multimodal"}:
        return ("text", "image")
    if "text" in tokens:
        return ("text",)
    return None


def _modalities_from_model_entry(entry: dict[str, Any]) -> tuple[str, ...] | None:
    candidates: list[Any] = [
        entry.get("input_modalities"),
        entry.get("inputModalities"),
        entry.get("input"),
    ]
    modalities = entry.get("modalities")
    if isinstance(modalities, dict):
        candidates.extend(
            [modalities.get("input"), modalities.get("input_modalities")]
        )
    else:
        candidates.append(modalities)
    architecture = entry.get("architecture")
    if isinstance(architecture, dict):
        candidates.append(architecture.get("input_modalities"))
    for candidate in candidates:
        parsed = _normalize_probe_modalities(candidate)
        if parsed is not None:
            return parsed
    return None


def _find_model_entry(payload: Any, model: str) -> dict[str, Any] | None:
    entries: Any = None
    if isinstance(payload, dict):
        for key in ("data", "models"):
            if isinstance(payload.get(key), list):
                entries = payload[key]
                break
        if entries is None and isinstance(payload.get("data"), dict):
            candidate = payload["data"].get(model)
            if isinstance(candidate, dict):
                return candidate
    elif isinstance(payload, list):
        entries = payload
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if model in {entry.get("id"), entry.get("name"), entry.get("model")}:
                return entry
    return None


def detect_model_input_modalities(
    *,
    base_url: str,
    model: str,
    api_key: str | None = None,
    timeout: float = 3.0,
) -> tuple[str, ...] | None:
    """Query the upstream `/models` metadata for input modalities.

    Returns None when the endpoint is unavailable or does not publish modality
    information; callers fall back to the configured or default modality set.
    """
    url = base_url.rstrip("/") + "/models"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    entry = _find_model_entry(payload, model)
    if entry is None:
        return None
    return _modalities_from_model_entry(entry)


def resolve_model_input_modalities(
    configured: Sequence[str] | None = None,
    *,
    base_url: str,
    model: str,
    api_key: str | None = None,
    timeout: float = 3.0,
) -> tuple[str, ...]:
    """Resolve modalities from explicit config, upstream metadata, or the default."""
    if configured is not None:
        normalized = normalize_model_input_modalities(configured)
        assert normalized is not None
        return normalized
    detected = detect_model_input_modalities(
        base_url=base_url,
        model=model,
        api_key=api_key,
        timeout=timeout,
    )
    return detected or DEFAULT_MODEL_INPUT_MODALITIES


__all__ = [
    "DEFAULT_MODEL_INPUT_MODALITIES",
    "DEFAULT_SYSTEM_PROMPT",
    "MODEL_INPUT_MODALITIES",
    "ModelConfig",
    "detect_model_input_modalities",
    "normalize_model_input_modalities",
    "resolve_model_input_modalities",
]
