from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from webhook2rabbitmq.config import load_settings
from webhook2rabbitmq.rabbitmq import RabbitMQPublisher
from webhook2rabbitmq.routes import register_routes
from webhook2rabbitmq.schemas import Settings
from webhook2rabbitmq.storage import SpoolStorage
from webhook2rabbitmq.worker import RetryWorker

logging.basicConfig(level=logging.INFO)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    publisher = RabbitMQPublisher(settings.rabbitmq)
    storage = SpoolStorage(settings.storage)
    worker = RetryWorker(publisher, storage, settings.storage)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Best-effort: if RabbitMQ is down at startup, the worker keeps retrying.
        await publisher.connect()
        worker.start()
        try:
            yield
        finally:
            await worker.stop()
            await publisher.close()

    app = FastAPI(title="webhook2rabbitmq", lifespan=lifespan)
    app.state.settings = settings
    app.state.publisher = publisher
    app.state.storage = storage

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {
            "status": "ok",
            "rabbitmq_connected": publisher.is_connected,
            "pending_spooled_events": storage.pending_count(),
        }

    register_routes(
        app,
        settings.routes,
        settings.app,
        publisher,
        storage,
        settings.server.max_body_bytes,
    )

    return app


app = create_app()
