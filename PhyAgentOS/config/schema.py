"""Forge and Skill runtime configuration schema using Pydantic."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel
from pydantic_settings import BaseSettings


class Base(BaseModel):
    """Base model that accepts both camelCase and snake_case keys."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


DEFAULT_RESOURCE_REGISTRY_URL = "https://paos-resource-platform.dev.x-era.com"


class ResourceRegistryConfig(Base):
    """Public artifact registry used for Skill and Forge Runtime downloads."""

    url: str = DEFAULT_RESOURCE_REGISTRY_URL

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if normalized and not normalized.startswith(("http://", "https://")):
            raise ValueError("resourceRegistry.url must be an HTTP(S) URL")
        return normalized


class AgentModelConfig(Base):
    """Model selected by the PAOS agent host and resolved by the Node Core."""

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
    input: list[str] | None = None

    @field_validator("provider", "model", "base_url")
    @classmethod
    def validate_non_empty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("agent model fields must be non-empty")
        return normalized

    @field_validator("context_window", "reserve_tokens", "keep_recent_tokens")
    @classmethod
    def validate_positive_context_limit(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("agentHost.model context limits must be positive")
        return value

    @model_validator(mode="after")
    def validate_reserve_tokens(self) -> "AgentModelConfig":
        if (
            self.context_window is not None
            and self.reserve_tokens is not None
            and self.reserve_tokens >= self.context_window
        ):
            raise ValueError(
                "agentHost.model.reserveTokens must be smaller than contextWindow"
            )
        return self

    @field_validator("thinking_level")
    @classmethod
    def validate_thinking_level(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("agentHost.model.thinkingLevel must not be empty")
        return normalized

    @field_validator("input")
    @classmethod
    def validate_input_modalities(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized: list[str] = []
        for item in value:
            token = item.strip().lower() if isinstance(item, str) else ""
            if token not in {"text", "image"}:
                raise ValueError("agentHost.model.input supports only 'text' and 'image'")
            if token not in normalized:
                normalized.append(token)
        if not normalized:
            raise ValueError("agentHost.model.input must not be empty")
        return normalized


class AgentConfig(Base):
    """Conversation host settings; Gateway tools remain owned by Skill Runtime."""

    system_prompt: str | None = None
    conversation_dir: str | None = None
    coding_tools: bool = True
    model: AgentModelConfig = Field(default_factory=AgentModelConfig)

    @model_validator(mode="before")
    @classmethod
    def reject_forge_urls(cls, value: Any) -> Any:
        if isinstance(value, dict):
            forbidden = sorted(
                set(value) & {"gatewayUrl", "gateway_url", "forgeUrl", "forge_url"}
            )
            if forbidden:
                raise ValueError(
                    "Forge Gateway URLs are unsupported in agentHost configuration; "
                    "the active installed Skill is the only source: "
                    + ", ".join(forbidden)
                )
        return value

    @field_validator("conversation_dir")
    @classmethod
    def validate_conversation_dir(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("agentHost.conversationDir must not be empty")
        return normalized


class Config(BaseSettings):
    """Root configuration for the Forge and Skill runtime CLI."""

    resource_registry: ResourceRegistryConfig = Field(default_factory=ResourceRegistryConfig)
    agent_host: AgentConfig = Field(default_factory=AgentConfig)

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_runtime_config(cls, value: Any) -> Any:
        if isinstance(value, dict) and "runtime" in value:
            raise ValueError(
                "legacy `runtime` configuration is unsupported; remove it"
            )
        if isinstance(value, dict) and isinstance(value.get("forge"), dict):
            unsupported = sorted(
                set(value["forge"])
                & {
                    "enabled",
                    "baseUrl",
                    "base_url",
                    "apiVersion",
                    "api_version",
                    "url",
                    "gatewayUrl",
                    "gateway_url",
                    "forgeUrl",
                    "forge_url",
                }
            )
            if unsupported:
                raise ValueError(
                    "Forge execution endpoints come only from an active installed Skill; "
                    f"remove unsupported forge key(s): {', '.join(unsupported)}"
                )
        return value

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
        env_prefix="PhyAgentOS_",
        env_nested_delimiter="__",
    )
