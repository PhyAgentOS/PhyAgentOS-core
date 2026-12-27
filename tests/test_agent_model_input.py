from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.agent_host import config as host_config
from PhyAgentOS.agent_host.config import (
    DEFAULT_MODEL_INPUT_MODALITIES,
    ModelConfig,
    detect_model_input_modalities,
    normalize_model_input_modalities,
    resolve_model_input_modalities,
)
from PhyAgentOS.config.schema import AgentModelConfig


class FakeResponse:
    def __init__(self, payload: Any) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


def test_normalize_model_input_modalities() -> None:
    assert normalize_model_input_modalities(None) is None
    assert normalize_model_input_modalities(["image", "text", "image"]) == (
        "image",
        "text",
    )
    assert normalize_model_input_modalities(["text"]) == ("text",)
    with pytest.raises(ValueError, match="unsupported"):
        normalize_model_input_modalities(["audio"])
    with pytest.raises(ValueError, match="non-empty|must not be empty"):
        normalize_model_input_modalities([])


def test_model_config_wire_includes_resolved_input_modalities() -> None:
    config = ModelConfig(
        provider="openai-compatible",
        model="m",
        base_url="http://model.test/v1",
        input=("text", "image"),
    )
    assert config.to_wire()["input"] == ["text", "image"]


def test_model_config_wire_includes_compaction_settings() -> None:
    config = ModelConfig(
        provider="openai-compatible",
        model="m",
        base_url="http://model.test/v1",
        context_window=1048576,
        reserve_tokens=248576,
        keep_recent_tokens=20000,
    )
    wire = config.to_wire()
    assert wire["contextWindow"] == 1048576
    assert wire["reserveTokens"] == 248576
    assert wire["keepRecentTokens"] == 20000


def test_agent_model_config_validates_compaction_settings() -> None:
    config = AgentModelConfig(
        contextWindow=1048576, reserveTokens=248576, keepRecentTokens=20000
    )
    assert config.context_window == 1048576
    assert config.reserve_tokens == 248576
    assert config.keep_recent_tokens == 20000
    with pytest.raises(ValidationError):
        AgentModelConfig(contextWindow=0)
    with pytest.raises(ValidationError):
        AgentModelConfig(reserveTokens=-1)
    with pytest.raises(ValidationError):
        AgentModelConfig(keepRecentTokens=0)
    with pytest.raises(ValidationError, match="smaller than contextWindow"):
        AgentModelConfig(contextWindow=100, reserveTokens=100)


def test_default_context_is_one_million_with_800k_compaction_threshold() -> None:
    assert ModelConfig().context_window == 1048576
    assert ModelConfig().reserve_tokens == 248576
    schema_config = AgentModelConfig()
    assert schema_config.context_window == 1048576
    assert schema_config.reserve_tokens == 248576


def test_detect_model_input_modalities_reads_common_upstream_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        host_config.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(
            {
                "data": [
                    {
                        "id": "vision-model",
                        "architecture": {"input_modalities": ["text", "image"]},
                    }
                ]
            }
        ),
    )
    assert detect_model_input_modalities(
        base_url="http://model.test/v1", model="vision-model"
    ) == ("text", "image")

    monkeypatch.setattr(
        host_config.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(
            {"data": [{"id": "text-model", "modalities": ["text"]}]}
        ),
    )
    assert detect_model_input_modalities(
        base_url="http://model.test/v1", model="text-model"
    ) == ("text",)

    monkeypatch.setattr(
        host_config.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(
            {
                "data": [
                    {
                        "id": "plain-model",
                        "supported_endpoint_types": ["openai"],
                    }
                ]
            }
        ),
    )
    assert (
        detect_model_input_modalities(
            base_url="http://model.test/v1", model="plain-model"
        )
        is None
    )


def test_resolve_model_input_modalities_prefers_config_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_probe(**_kwargs: Any) -> None:
        raise AssertionError("explicit configuration must not query upstream")

    monkeypatch.setattr(host_config, "detect_model_input_modalities", fail_probe)
    assert resolve_model_input_modalities(
        ["text"], base_url="http://model.test/v1", model="m"
    ) == ("text",)

    monkeypatch.setattr(
        host_config,
        "detect_model_input_modalities",
        lambda **_kwargs: None,
    )
    assert (
        resolve_model_input_modalities(
            None, base_url="http://model.test/v1", model="m"
        )
        == DEFAULT_MODEL_INPUT_MODALITIES
    )


def test_agent_model_config_validates_input_modalities() -> None:
    assert AgentModelConfig(input=["text", "image"]).input == ["text", "image"]
    with pytest.raises(ValidationError):
        AgentModelConfig(input=["audio"])
    with pytest.raises(ValidationError):
        AgentModelConfig(input=[])


def test_model_config_wire_includes_reasoning_and_thinking_level() -> None:
    config = ModelConfig(
        provider="openai-compatible",
        model="m",
        base_url="http://model.test/v1",
        reasoning=True,
        thinking_level="high",
    )
    wire = config.to_wire()
    assert wire["reasoning"] is True
    assert wire["thinkingLevel"] == "high"


def test_agent_config_validates_reasoning_level_and_coding_tools() -> None:
    from PhyAgentOS.config.schema import AgentConfig

    config = AgentModelConfig(thinkingLevel=" HIGH ")
    assert config.thinking_level == "high"
    with pytest.raises(ValidationError):
        AgentModelConfig(thinkingLevel="")
    assert AgentConfig(coding_tools=True).coding_tools is True
    assert AgentConfig().coding_tools is True
