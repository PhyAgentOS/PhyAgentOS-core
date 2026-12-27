"""Configure the default Agent model from a terminal."""

import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import typer

from PhyAgentOS.config.loader import get_config_path, load_config
from PhyAgentOS.config.schema import AgentModelConfig

_SAVED_KEY_ENV = "PHYAGENTOS_AGENT_SAVED_API_KEY"


@dataclass(frozen=True)
class ProviderPreset:
    """One selectable OpenAI-compatible model provider."""

    key: str
    label: str
    base_url: str
    model: str
    api_key_env: str


_PROVIDERS = (
    ProviderPreset(
        "deepseek",
        "DeepSeek",
        "https://api.deepseek.com/v1",
        "deepseek-chat",
        "DEEPSEEK_API_KEY",
    ),
    ProviderPreset(
        "openai",
        "OpenAI",
        "https://api.openai.com/v1",
        "gpt-4o-mini",
        "OPENAI_API_KEY",
    ),
    ProviderPreset(
        "openrouter",
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        "openai/gpt-4o-mini",
        "OPENROUTER_API_KEY",
    ),
    ProviderPreset(
        "custom",
        "Custom OpenAI-compatible endpoint",
        "",
        "",
        "",
    ),
)


def can_prompt() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid JSON in {path}") from error
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def _write_private_object(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _auth_path() -> Path:
    return get_config_path().parent / "agent" / "auth.json"


def resolve_credential(provider: str, base_url: str, key_env: str | None) -> dict[str, str] | None:
    """Return worker environment overrides, or None if authentication is missing."""
    if provider != "openai-compatible" or not key_env:
        return {}
    if key_env == _SAVED_KEY_ENV:
        key = _read_object(_auth_path()).get(base_url.rstrip("/"))
        return {key_env: key} if isinstance(key, str) and key else None
    return {} if os.environ.get(key_env) else None


def _matching_provider(base_url: str) -> ProviderPreset | None:
    normalized = base_url.rstrip("/")
    for provider in _PROVIDERS:
        if provider.key != "custom" and provider.base_url == normalized:
            return provider
    return None


def _select_provider(current: AgentModelConfig) -> ProviderPreset:
    matched = _matching_provider(current.base_url)
    default_index = _PROVIDERS.index(matched) + 1 if matched else len(_PROVIDERS)
    typer.echo("Model provider:")
    for index, provider in enumerate(_PROVIDERS, 1):
        typer.echo(f"  {index}. {provider.label}")
    while True:
        raw = typer.prompt("Select provider", default=str(default_index)).strip()
        try:
            index = int(raw)
        except ValueError:
            typer.echo("Enter one of the numbers above.")
            continue
        if 1 <= index <= len(_PROVIDERS):
            return _PROVIDERS[index - 1]
        typer.echo("Enter one of the numbers above.")


def _validate_base_url(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    url = urlsplit(normalized)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Enter an HTTP(S) model base URL without credentials, a query, or a fragment.")
    return normalized


def configure_model(current: AgentModelConfig) -> AgentModelConfig:
    config_path = get_config_path()
    # Refuse to overwrite unreadable configuration, even if the normal loader used defaults.
    config = _read_object(config_path)
    typer.echo("PAOS Agent setup (OpenAI-compatible models)")
    provider = _select_provider(current)
    same_endpoint = bool(
        provider.key != "custom" and provider.base_url == current.base_url.rstrip("/")
    )
    if provider.key == "custom":
        default_url = current.base_url if _matching_provider(current.base_url) is None else None
        base_url = _validate_base_url(typer.prompt("Base URL", default=default_url))
        same_endpoint = base_url == current.base_url.rstrip("/")
        model_default = current.model if same_endpoint else None
        env_default = (
            current.api_key_env
            if same_endpoint
            and current.api_key_env
            and current.api_key_env != _SAVED_KEY_ENV
            else "OPENAI_API_KEY"
        )
    else:
        base_url = provider.base_url
        typer.echo(f"Base URL: {base_url}")
        model_default = current.model if same_endpoint else provider.model
        env_default = (
            current.api_key_env
            if same_endpoint and current.api_key_env and current.api_key_env != _SAVED_KEY_ENV
            else provider.api_key_env
        )
    model = typer.prompt("Model ID", default=model_default).strip()
    if not model:
        raise ValueError("Enter a model ID.")

    use_env = os.environ.get(env_default)
    methods = "key (save an API key), env (read an environment variable)"
    if provider.key == "custom":
        methods += ", none (keyless endpoint)"
    typer.echo(f"Authentication methods: {methods}")
    method = typer.prompt(
        "Authentication", default="env" if use_env else "key"
    ).strip().lower()
    key = None
    key_env: str | None
    if method == "key":
        key = typer.prompt("API key", hide_input=True).strip()
        if not key:
            raise ValueError("Enter an API key.")
        key_env = _SAVED_KEY_ENV
    elif method == "env":
        key_env = typer.prompt("API key environment variable", default=env_default).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env) or key_env == _SAVED_KEY_ENV:
            raise ValueError("Enter a valid environment variable name.")
        if not os.environ.get(key_env):
            raise ValueError(f"Set {key_env} in this terminal and rerun `paos setup`.")
    elif method == "none" and provider.key == "custom":
        key_env = None
    else:
        raise ValueError("Choose key or env.")

    selected = AgentModelConfig(
        provider="openai-compatible",
        model=model,
        base_url=base_url,
        api_key_env=key_env,
        temperature=current.temperature,
        max_tokens=current.max_tokens,
        context_window=current.context_window,
        reserve_tokens=current.reserve_tokens,
        keep_recent_tokens=current.keep_recent_tokens,
        reasoning=current.reasoning,
        thinking_level=current.thinking_level,
        input=current.input,
    )
    agent_config = config.pop("agent_host", {})
    agent_config = config.get("agentHost", agent_config)
    model_config = agent_config.setdefault("model", {})
    for field in ("base_url", "api_key_env"):
        model_config.pop(field, None)
    model_config.update(provider=selected.provider, model=model, baseUrl=base_url, apiKeyEnv=key_env)
    config["agentHost"] = agent_config
    if key is not None:
        auth_path = _auth_path()
        keys = _read_object(auth_path)
        keys[base_url] = key
        _write_private_object(auth_path, keys)
    _write_private_object(config_path, config)
    typer.echo(f"Saved Agent model {model} to {config_path}.")
    return selected


def agent_setup() -> None:
    """Configure the default Agent model and its credentials."""
    if not can_prompt():
        typer.echo("Run `paos setup` in an interactive terminal.", err=True)
        raise typer.Exit(1)
    try:
        configure_model(load_config().agent_host.model)
    except (OSError, ValueError) as error:
        typer.echo(f"Model setup error: {error}", err=True)
        raise typer.Exit(1) from error
