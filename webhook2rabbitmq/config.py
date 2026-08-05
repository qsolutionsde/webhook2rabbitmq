"""Settings entrypoint.

All layering (env vars > .env file > YAML file > defaults) happens inside
Settings itself (see schemas.Settings.settings_customise_sources). This
module exposes load_settings() so callers can optionally pin a YAML path
via an instance-local settings source, without mutating process environment.
"""
from __future__ import annotations

from pathlib import Path

from webhook2rabbitmq.schemas import Settings


def load_settings(path: str | Path | None = None) -> Settings:
    """Build Settings, optionally forcing a specific YAML config file path.

    Without `path`, the YAML file is whatever WEBHOOK2RABBITMQ_CONFIG_FILE
    points to (default: ./config.yaml), same as constructing Settings()
    directly.
    """
    if path is None:
        return Settings()
    return Settings.from_config_file(path)
