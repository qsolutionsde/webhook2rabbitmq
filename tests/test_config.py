from __future__ import annotations

import pytest
from pydantic import ValidationError

from webhook2rabbitmq.config import load_settings
from webhook2rabbitmq.schemas import Settings


def test_defaults_with_no_config_file(tmp_path):
    settings = load_settings(tmp_path / "missing.yaml")
    assert settings.rabbitmq.url == "amqp://guest:guest@localhost:5672/"
    assert settings.routes == []


def test_yaml_file_is_loaded(tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        """
app:
  source: "urn:from-yaml"
rabbitmq:
  exchange: "from-yaml-exchange"
routes:
  - name: demo
    path: /webhooks/demo
    type: com.example.demo
"""
    )
    settings = load_settings(config_file)
    assert settings.app.source == "urn:from-yaml"
    assert settings.rabbitmq.exchange == "from-yaml-exchange"
    assert [r.name for r in settings.routes] == ["demo"]


def test_env_vars_override_yaml(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text("rabbitmq:\n  url: amqp://from-yaml/\n")
    monkeypatch.setenv("WEBHOOK2RABBITMQ_RABBITMQ__URL", "amqp://from-env/")
    settings = load_settings(config_file)
    assert settings.rabbitmq.url == "amqp://from-env/"


def test_routes_can_be_set_entirely_via_env_json(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "WEBHOOK2RABBITMQ_ROUTES",
        '[{"name": "envroute", "path": "/webhooks/env", "type": "com.example.env"}]',
    )
    settings = load_settings(tmp_path / "missing.yaml")
    assert [r.name for r in settings.routes] == ["envroute"]


def test_duplicate_route_names_rejected():
    with pytest.raises(ValidationError):
        Settings(
            routes=[
                {"name": "dup", "path": "/a", "type": "t"},
                {"name": "dup", "path": "/b", "type": "t"},
            ]
        )


def test_duplicate_route_paths_rejected():
    with pytest.raises(ValidationError):
        Settings(
            routes=[
                {"name": "a", "path": "/same", "type": "t"},
                {"name": "b", "path": "/same", "type": "t"},
            ]
        )


def test_route_path_must_start_with_slash():
    with pytest.raises(ValidationError):
        Settings(routes=[{"name": "a", "path": "no-leading-slash", "type": "t"}])


@pytest.mark.parametrize(
    "route",
    [
        {"name": "a", "path": "/a", "type": "t", "secret_header": "X-Secret"},
        {"name": "a", "path": "/a", "type": "t", "secret_value": "s3cr3t"},
    ],
)
def test_partial_secret_config_rejected(route: dict):
    with pytest.raises(ValidationError, match="secret_header and secret_value"):
        Settings(routes=[route])


def test_complete_secret_config_accepted():
    settings = Settings(
        routes=[
            {
                "name": "a",
                "path": "/a",
                "type": "t",
                "secret_header": "X-Secret",
                "secret_value": "s3cr3t",
            }
        ]
    )
    assert settings.routes[0].secret_header == "X-Secret"
    assert settings.routes[0].secret_value == "s3cr3t"
