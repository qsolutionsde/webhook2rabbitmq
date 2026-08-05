from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from webhook2rabbitmq.events import (
    DEFAULT_CLOUDEVENTS_CONTENT_TYPE,
    build_cloud_event,
    build_extensions,
    sanitize_extension_name,
    to_rabbitmq_message,
)
from webhook2rabbitmq.schemas import AppMetadata, RouteConfig


def _route(**overrides: Any) -> RouteConfig:
    defaults: dict[str, Any] = dict(name="demo", path="/webhooks/demo", type="com.example.demo")
    defaults.update(overrides)
    return RouteConfig(**defaults)


def test_sanitize_extension_name_strips_invalid_chars():
    assert sanitize_extension_name("API_Version") == "apiversion"
    assert sanitize_extension_name("x-request-id") == "xrequestid"


def test_sanitize_extension_name_rejects_empty_result():
    with pytest.raises(ValueError):
        sanitize_extension_name("___")


@pytest.mark.parametrize(
    "metadata",
    [
        {"type": "evil"},
        {"source": "urn:evil"},
        {"id": "evil-id"},
        {"time": "not-a-time"},
        {"webhookroute": "hijacked"},
        {"Type": "evil"},  # sanitizes to reserved "type"
    ],
)
def test_reserved_metadata_names_rejected(metadata: dict[str, str]):
    with pytest.raises(ValueError, match="reserved CloudEvents name"):
        build_extensions(AppMetadata(), _route(metadata=metadata), None)


def test_reserved_app_extra_names_rejected():
    with pytest.raises(ValueError, match="reserved CloudEvents name"):
        build_extensions(AppMetadata(extra={"appsource": "hijacked"}), _route(), None)


def test_build_cloud_event_merges_app_and_route_metadata():
    app_meta = AppMetadata(source="urn:app", environment="prod", extra={"team": "platform"})
    route = _route(metadata={"upstream": "github", "api_version": "2022-11-28"})

    event = build_cloud_event(route, app_meta, {"hello": "world"}, "application/json")

    assert event.get_type() == "com.example.demo"
    assert event.get_source() == "urn:app"
    assert event.get_extension("webhookroute") == "demo"
    assert event.get_extension("appenv") == "prod"
    assert event.get_extension("team") == "platform"
    assert event.get_extension("upstream") == "github"
    assert event.get_extension("apiversion") == "2022-11-28"


def test_route_source_overrides_app_source():
    app_meta = AppMetadata(source="urn:app")
    route = _route(source="urn:route-specific")
    event = build_cloud_event(route, app_meta, None, None)
    assert event.get_source() == "urn:route-specific"
    # app-level source is still recorded for general routing purposes
    assert event.get_extension("appsource") == "urn:app"


def test_time_is_set_at_receipt_and_is_recent():
    event = build_cloud_event(_route(), AppMetadata(), None, None)
    event_time = event.get_time()
    assert event_time is not None
    now = datetime.now(UTC)
    assert abs((now - event_time).total_seconds()) < 5


def test_serialized_message_contains_the_events_time_and_data():
    event = build_cloud_event(_route(), AppMetadata(), {"a": 1}, "application/json")
    event_time = event.get_time()
    assert event_time is not None
    message = to_rabbitmq_message(event)

    payload = json.loads(message.body)
    assert payload["time"] == event_time.isoformat().replace("+00:00", "Z")
    assert payload["data"] == {"a": 1}
    assert message.content_type == DEFAULT_CLOUDEVENTS_CONTENT_TYPE
