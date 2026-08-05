"""Registers one FastAPI POST route per configured webhook.

Each handler: builds a CloudEvent from the raw payload plus the route's
and app's metadata, tries to publish it straight to RabbitMQ, and falls
back to the disk spool if that fails.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, status

from webhook2rabbitmq.events import (
    DEFAULT_CLOUDEVENTS_CONTENT_TYPE,
    build_cloud_event,
    to_rabbitmq_message,
)
from webhook2rabbitmq.rabbitmq import RabbitMQPublisher
from webhook2rabbitmq.schemas import AppMetadata, RouteConfig
from webhook2rabbitmq.storage import SpoolStorage

logger = logging.getLogger(__name__)


def _parse_body(raw: bytes, content_type: str) -> Any:
    if not raw:
        return None
    if "json" in content_type.lower():
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Payload declared content-type %r but is not valid JSON", content_type)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw


async def _read_body(request: Request, max_body_bytes: int) -> bytes:
    """Read the request body incrementally, enforcing a byte limit.

    Does not trust Content-Length: the limit is applied to bytes actually
    received from the stream so oversized bodies are rejected with 413 as
    soon as the limit is exceeded.
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_body_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Payload Too Large",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _check_secret(request: Request, route: RouteConfig) -> None:
    if not route.secret_header:
        return
    provided = request.headers.get(route.secret_header)
    if provided is None or provided != route.secret_value:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid webhook secret"
        )


def register_routes(
    app: FastAPI,
    routes: list[RouteConfig],
    app_meta: AppMetadata,
    publisher: RabbitMQPublisher,
    storage: SpoolStorage,
    max_body_bytes: int,
) -> None:
    for route in routes:
        _register_one(app, route, app_meta, publisher, storage, max_body_bytes)


def _register_one(
    app: FastAPI,
    route: RouteConfig,
    app_meta: AppMetadata,
    publisher: RabbitMQPublisher,
    storage: SpoolStorage,
    max_body_bytes: int,
) -> None:
    routing_key = route.routing_key or route.name

    async def handler(request: Request) -> Response:
        _check_secret(request, route)

        raw = await _read_body(request, max_body_bytes)
        content_type = request.headers.get("content-type", "application/json")
        data = _parse_body(raw, content_type)
        datacontenttype = content_type.split(";")[0].strip() if data is not None else None

        event = build_cloud_event(
            route=route,
            app_meta=app_meta,
            data=data,
            datacontenttype=datacontenttype,
            client_host=request.client.host if request.client else None,
        )
        message = to_rabbitmq_message(event)
        body_content_type = message.content_type or DEFAULT_CLOUDEVENTS_CONTENT_TYPE

        published = await publisher.publish(routing_key, message.body, body_content_type)
        if not published:
            storage.spool(routing_key, body_content_type, message.body)

        return Response(
            content=json.dumps(
                {"id": event.get_id(), "status": "published" if published else "queued"}
            ),
            media_type="application/json",
            status_code=status.HTTP_202_ACCEPTED,
        )

    handler.__name__ = f"webhook_{route.name}"
    app.add_api_route(
        route.path,
        handler,
        methods=["POST"],
        name=f"webhook_{route.name}",
        summary=f"Webhook: {route.name}",
    )
