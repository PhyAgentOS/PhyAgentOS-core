"""Configuration loading utilities."""

import json
from pathlib import Path

from PhyAgentOS.config.schema import Config


def get_config_path() -> Path:
    """Get the configuration file path."""
    return Path.home() / ".PhyAgentOS" / "config.json"


def load_config() -> Config:
    """Load configuration from the default file, falling back to defaults.

    Unknown fields from older releases are ignored so an existing user config
    remains readable after agent execution settings were removed.
    """
    path = get_config_path()

    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            print(f"Warning: Failed to load config from {path}: {e}")
            print("Using default configuration.")
        else:
            return Config.model_validate(data)

    return Config()
