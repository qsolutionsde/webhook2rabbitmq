"""End-to-end tests against the real FastAPI app.

No RabbitMQ broker is available in this test environment, so these exercise
the app's actual behavior under a RabbitMQ outage: every publish attempt
fails for real (connection refused) and falls back to the disk spool.
"""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from webhook2rabbitmq.main import create_app
from webhook2rabbitmq.schemas import (
    AppMetadata,
    RabbitMQConfig,
    RouteConfig,
    ServerConfig,
    Settings,
    StorageConfig,
)


def _settings(tmp_path, routes: list[RouteConfig]) -> Settings:
    return Settings(
        app=AppMetadata(source="urn:test-app"),
        rabbitmq=RabbitMQConfig(
            url="amqp://guest:guest@127.0.0.1:59999/",  # nothing listens here
            publish_timeout_seconds=1,
        ),
        storage=StorageConfig(data_dir=str(tmp_path / "spool"), flush_interval_seconds=3600),
        routes=routes,
    )


def test_webhook_is_spooled_to_disk_when_rabbitmq_is_unreachable(tmp_path):
    routes = [RouteConfig(name="demo", path="/webhooks/demo", type="com.example.demo")]
    app = create_app(_settings(tmp_path, routes))

    with TestClient(app) as client:
        response = client.post("/webhooks/demo", json={"hello": "world"})
        assert response.status_code == 202
        body = response.json()
        assert body["status"] == "queued"
        assert "id" in body

        health = client.get("/healthz").json()
        assert health["rabbitmq_connected"] is False
        assert health["pending_spooled_events"] == 1

    spooled = list((tmp_path / "spool").glob("*.json"))
    assert len(spooled) == 1
    envelope = json.loads(spooled[0].read_text())
    assert envelope["routing_key"] == "demo"
    assert envelope["event"]["data"] == {"hello": "world"}
    assert envelope["event"]["source"] == "urn:test-app"


def test_secret_header_is_enforced(tmp_path):
    routes = [
        RouteConfig(
            name="protected",
            path="/webhooks/protected",
            type="com.example.protected",
            secret_header="X-Webhook-Secret",
            secret_value="topsecret",
        )
    ]
    app = create_app(_settings(tmp_path, routes))

    with TestClient(app) as client:
        missing = client.post("/webhooks/protected", json={})
        assert missing.status_code == 401

        wrong = client.post(
            "/webhooks/protected", json={}, headers={"X-Webhook-Secret": "nope"}
        )
        assert wrong.status_code == 401

        correct = client.post(
            "/webhooks/protected", json={}, headers={"X-Webhook-Secret": "topsecret"}
        )
        assert correct.status_code == 202


def test_routing_key_defaults_to_route_name(tmp_path):
    routes = [
        RouteConfig(
            name="withkey", path="/webhooks/withkey", type="com.example.x", routing_key="custom.key"
        )
    ]
    app = create_app(_settings(tmp_path, routes))

    with TestClient(app) as client:
        client.post("/webhooks/withkey", json={})

    spooled = list((tmp_path / "spool").glob("*.json"))
    envelope = json.loads(spooled[0].read_text())
    assert envelope["routing_key"] == "custom.key"


def test_oversized_body_is_rejected_with_413(tmp_path):
    routes = [RouteConfig(name="demo", path="/webhooks/demo", type="com.example.demo")]
    settings = _settings(tmp_path, routes)
    settings = settings.model_copy(update={"server": ServerConfig(max_body_bytes=64)})
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.post("/webhooks/demo", content=b"x" * 65)
        assert response.status_code == 413

    assert list((tmp_path / "spool").glob("*.json")) == []
