"""Background task: keeps trying to (re)connect to RabbitMQ and, whenever
connected, flushes anything sitting in the disk spool. One loop covers both
concerns since flushing only ever makes sense right after confirming we're
connected.
"""
from __future__ import annotations

import asyncio
import logging

from webhook2rabbitmq.rabbitmq import Publisher
from webhook2rabbitmq.schemas import StorageConfig
from webhook2rabbitmq.storage import SpoolStorage

logger = logging.getLogger(__name__)


class RetryWorker:
    def __init__(
        self,
        publisher: Publisher,
        storage: SpoolStorage,
        config: StorageConfig,
    ) -> None:
        self._publisher = publisher
        self._storage = storage
        self._interval = config.flush_interval_seconds
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="rabbitmq-retry-worker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        # Try to connect immediately on startup instead of waiting a full interval.
        await self._tick()
        while True:
            await asyncio.sleep(self._interval)
            await self._tick()

    async def _tick(self) -> None:
        try:
            if not self._publisher.is_connected:
                await self._publisher.connect()
            if self._publisher.is_connected:
                await self._storage.flush(self._publisher)
        except Exception:  # noqa: BLE001 - the loop must never die
            logger.exception("Unexpected error in RabbitMQ retry worker")
