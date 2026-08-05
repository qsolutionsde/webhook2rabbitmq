"""Builds CloudEvents from inbound webhook payloads.

Two layers of metadata are merged into every event's extension attributes:
app-level (general routing info, same on every route) and per-route
(what the specific upstream system needs). See schemas.AppMetadata and
schemas.RouteConfig.
"""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from cloudevents.core.bindings.rabbitmq import RabbitMQMessage, to_structured_event
from cloudevents.core.formats.json import JSONFormat
from cloudevents.core.v1.event import CloudEvent

from webhook2rabbitmq.schemas import AppMetadata, RouteConfig

# CloudEvents extension attribute names may only contain lowercase letters and digits.
_INVALID_EXTENSION_CHARS = re.compile(r"[^a-z0-9]")
_JSON_FORMAT = JSONFormat()

DEFAULT_CLOUDEVENTS_CONTENT_TYPE = "application/cloudevents+json"

# Names that app.extra / route.metadata must not sanitize to: CloudEvents
# context attributes (would be overwritten by attributes.update) and the
# extensions this module always sets itself.
_RESERVED_EXTENSION_NAMES = frozenset(
    {
        "id",
        "source",
        "type",
        "specversion",
        "datacontenttype",
        "dataschema",
        "subject",
        "time",
        "data",
        "appsource",
        "appenv",
        "appinstance",
        "webhookroute",
        "webhookclientip",
    }
)


def sanitize_extension_name(name: str) -> str:
    sanitized = _INVALID_EXTENSION_CHARS.sub("", name.lower())
    if not sanitized:
        raise ValueError(
            f"metadata key {name!r} contains no valid CloudEvents extension characters "
            "(only a-z and 0-9 are allowed)"
        )
    return sanitized


def _extension_name(key: str) -> str:
    name = sanitize_extension_name(key)
    if name in _RESERVED_EXTENSION_NAMES:
        raise ValueError(
            f"metadata key {key!r} sanitizes to reserved CloudEvents name {name!r}"
        )
    return name


def build_extensions(
    app_meta: AppMetadata, route: RouteConfig, client_host: str | None
) -> dict[str, str]:
    extensions: dict[str, str] = {
        "appsource": app_meta.source,
        "appenv": app_meta.environment,
        "appinstance": app_meta.instance_id,
        "webhookroute": route.name,
    }
    if client_host:
        extensions["webhookclientip"] = client_host
    for key, value in app_meta.extra.items():
        extensions[_extension_name(key)] = str(value)
    for key, value in route.metadata.items():
        extensions[_extension_name(key)] = str(value)
    return extensions


def build_cloud_event(
    route: RouteConfig,
    app_meta: AppMetadata,
    data: Any,
    datacontenttype: str | None,
    client_host: str | None = None,
) -> CloudEvent:
    """Wrap an inbound payload as a CloudEvent.

    The 'time' attribute is set once, here, at receipt time. If RabbitMQ is
    down the same serialized event (this 'time' included) is what ends up on
    disk and is later republished unchanged, so retries never shift it.
    """
    attributes: dict[str, Any] = {
        "type": route.type,
        "source": route.source or app_meta.source,
        "id": str(uuid.uuid4()),
        "time": datetime.now(UTC),
    }
    if datacontenttype:
        attributes["datacontenttype"] = datacontenttype
    if route.subject:
        attributes["subject"] = route.subject
    attributes.update(build_extensions(app_meta, route, client_host))
    return CloudEvent(attributes, data)


def to_rabbitmq_message(event: CloudEvent) -> RabbitMQMessage:
    """Structured-mode encoding: the whole event, 'time' included, as the message body."""
    return to_structured_event(event, _JSON_FORMAT)
