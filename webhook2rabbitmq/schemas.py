"""Configuration models for webhook2rabbitmq.

Settings are layered, highest priority first: constructor kwargs (mainly
for tests) > environment variables > a YAML config file > field defaults.
See config.py for how the YAML file path is resolved and app/config.md /
README for the full list of env vars.

The two metadata levels map directly onto CloudEvents attributes/extensions:

- ``AppMetadata`` is merged into every event emitted by the app (general
  routing info: who sent it, from which deployment/environment).
- ``RouteConfig.metadata`` is merged into events emitted by that one route
  only (e.g. the upstream system's name, its API version).

Routes are naturally a YAML concern (a list of structured objects), but
since pydantic-settings JSON-decodes complex env values, the whole list can
also be supplied as one JSON blob via WEBHOOK2RABBITMQ_ROUTES for YAML-free,
env-only deployments.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from pydantic_settings.sources import YamlConfigSettingsSource

CONFIG_FILE_ENV_VAR = "WEBHOOK2RABBITMQ_CONFIG_FILE"
DEFAULT_CONFIG_FILE = "config.yaml"


class AppMetadata(BaseModel):
    """App-wide identity and routing info, attached to every CloudEvent."""

    source: Annotated[
        str,
        Field(description="Default CloudEvents 'source' URI, used unless a route overrides it."),
    ] = "urn:webhook2rabbitmq"
    environment: str = "development"
    instance_id: str = "webhook2rabbitmq"
    extra: Annotated[
        dict[str, str],
        Field(description="Extra CloudEvents extension attributes added to every event."),
    ] = {}


class RouteConfig(BaseModel):
    """One inbound webhook endpoint."""

    name: Annotated[
        str,
        Field(description="Unique route identifier; used as the RabbitMQ routing key by default."),
    ]
    path: Annotated[
        str, Field(description="HTTP path the webhook is served at, e.g. /webhooks/github.")
    ]
    type: Annotated[str, Field(description="CloudEvents 'type' attribute, e.g. com.github.push.")]
    source: Annotated[
        str | None,
        Field(description="Overrides the app-level CloudEvents 'source' for this route."),
    ] = None
    subject: Annotated[
        str | None,
        Field(description="Static CloudEvents 'subject' attribute for this route, if any."),
    ] = None
    routing_key: Annotated[
        str | None, Field(description="RabbitMQ routing key; defaults to the route name.")
    ] = None
    metadata: Annotated[
        dict[str, str],
        Field(
            description="Extra CloudEvents extension attributes added to events from this route."
        ),
    ] = {}
    secret_header: Annotated[
        str | None,
        Field(description="If set, incoming requests must carry this header to be accepted."),
    ] = None
    secret_value: Annotated[
        str | None, Field(description="Expected value of secret_header, if configured.")
    ] = None

    @field_validator("path")
    @classmethod
    def _path_must_start_with_slash(cls, v: str) -> str:
        if not v.startswith("/"):
            raise ValueError("route path must start with '/'")
        return v

    @field_validator("name")
    @classmethod
    def _name_no_slashes(cls, v: str) -> str:
        if "/" in v or not v:
            raise ValueError("route name must be non-empty and must not contain '/'")
        return v

    @model_validator(mode="after")
    def _secret_header_and_value_together(self) -> RouteConfig:
        if (self.secret_header is None) != (self.secret_value is None):
            raise ValueError("secret_header and secret_value must both be set or both be unset")
        return self


class RabbitMQConfig(BaseModel):
    url: Annotated[str, Field(description="AMQP connection URL.")] = (
        "amqp://guest:guest@localhost:5672/"
    )
    exchange: Annotated[
        str, Field(description="Topic exchange events are published to.")
    ] = "webhooks"
    exchange_type: str = "topic"
    durable: bool = True
    connect_retry_interval_seconds: Annotated[
        float,
        Field(description="Delay between reconnect attempts while RabbitMQ is unreachable."),
    ] = 5.0
    publish_timeout_seconds: float = 5.0


class StorageConfig(BaseModel):
    data_dir: Annotated[
        str, Field(description="Folder used to spool CloudEvents while RabbitMQ is unavailable.")
    ] = "./data"
    flush_interval_seconds: Annotated[
        float, Field(description="How often to retry flushing spooled events to RabbitMQ.")
    ] = 10.0
    flush_batch_size: Annotated[
        int, Field(description="Max number of spooled events flushed per attempt.")
    ] = 100


class ServerConfig(BaseModel):
    host: Annotated[str, Field(description="Interface uvicorn binds to.")] = "0.0.0.0"
    port: int = 8000
    log_level: str = "info"
    max_body_bytes: Annotated[
        int,
        Field(
            description="Maximum accepted webhook request body size in bytes.",
            gt=0,
        ),
    ] = 1_048_576


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WEBHOOK2RABBITMQ_",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )

    app: AppMetadata = AppMetadata()
    rabbitmq: RabbitMQConfig = RabbitMQConfig()
    storage: StorageConfig = StorageConfig()
    server: ServerConfig = ServerConfig()
    routes: list[RouteConfig] = []

    @field_validator("routes")
    @classmethod
    def _unique_names_and_paths(cls, routes: list[RouteConfig]) -> list[RouteConfig]:
        names = [r.name for r in routes]
        paths = [r.path for r in routes]
        if len(names) != len(set(names)):
            raise ValueError("route names must be unique")
        if len(paths) != len(set(paths)):
            raise ValueError("route paths must be unique")
        return routes

    @classmethod
    def _sources_for(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
        config_file: Path,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Priority, highest first: explicit kwargs > env vars > .env file >
        # YAML config file > field defaults. The YAML file is optional and
        # silently skipped by YamlConfigSettingsSource if it doesn't exist.
        yaml_settings = YamlConfigSettingsSource(settings_cls, yaml_file=config_file)
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            yaml_settings,
            file_secret_settings,
        )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        config_file = Path(os.environ.get(CONFIG_FILE_ENV_VAR, DEFAULT_CONFIG_FILE))
        return cls._sources_for(
            settings_cls,
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
            config_file,
        )

    @classmethod
    def from_config_file(cls, path: str | Path) -> Settings:
        """Build Settings loading YAML from ``path`` (no process-env mutation)."""
        config_file = Path(path)

        class _Settings(cls):
            @classmethod
            def settings_customise_sources(
                nested_cls,
                settings_cls: type[BaseSettings],
                init_settings: PydanticBaseSettingsSource,
                env_settings: PydanticBaseSettingsSource,
                dotenv_settings: PydanticBaseSettingsSource,
                file_secret_settings: PydanticBaseSettingsSource,
            ) -> tuple[PydanticBaseSettingsSource, ...]:
                return cls._sources_for(
                    settings_cls,
                    init_settings,
                    env_settings,
                    dotenv_settings,
                    file_secret_settings,
                    config_file,
                )

        return _Settings()
