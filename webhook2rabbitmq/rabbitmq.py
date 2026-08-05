"""RabbitMQ publisher with explicit, pollable connection state.

We deliberately use a plain (non-robust) connection and drive reconnection
ourselves from the background worker's poll loop (see worker.py), rather
than relying on aio-pika's RobustConnection. That keeps "are we connected
right now" a single cheap property check, which both the webhook handlers
and the spool-flush loop need to make their publish-or-spool decision.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractConnection, AbstractExchange

from webhook2rabbitmq.schemas import RabbitMQConfig

logger = logging.getLogger(__name__)


class Publisher(Protocol):
    """What SpoolStorage.flush and RetryWorker need from a publisher.

    Kept as a structural protocol (rather than typing against RabbitMQPublisher
    directly) so tests can swap in a lightweight fake without a broker.
    """

    @property
    def is_connected(self) -> bool: ...

    async def connect(self) -> bool: ...

    async def publish(
        self,
        routing_key: str,
        body: bytes,
        content_type: str,
        headers: dict[str, Any] | None = None,
    ) -> bool: ...


class RabbitMQPublisher:
    def __init__(self, config: RabbitMQConfig) -> None:
        self._config = config
        self._connection: AbstractConnection | None = None
        self._channel: AbstractChannel | None = None
        self._exchange: AbstractExchange | None = None

    @property
    def is_connected(self) -> bool:
        return (
            self._connection is not None
            and not self._connection.is_closed
            and self._exchange is not None
        )

    async def connect(self) -> bool:
        """Attempt a single connection. Returns True on success.

        Safe to call repeatedly; a no-op if already connected.
        """
        if self.is_connected:
            return True
        connection: AbstractConnection | None = None
        try:
            connection = await aio_pika.connect(
                self._config.url, timeout=self._config.publish_timeout_seconds
            )
            channel = await connection.channel()
            exchange = await channel.declare_exchange(
                self._config.exchange,
                aio_pika.ExchangeType(self._config.exchange_type),
                durable=self._config.durable,
            )
        except Exception as exc:  # noqa: BLE001 - any connection failure means "stay offline"
            logger.warning("RabbitMQ connection failed: %s", exc)
            if connection is not None and not connection.is_closed:
                try:
                    await connection.close()
                except Exception:  # noqa: BLE001 - best-effort cleanup
                    pass
            await self._reset()
            return False

        self._connection = connection
        self._channel = channel
        self._exchange = exchange
        logger.info(
            "Connected to RabbitMQ at %s (exchange=%s)", self._config.url, self._config.exchange
        )
        return True

    async def publish(
        self,
        routing_key: str,
        body: bytes,
        content_type: str,
        headers: dict[str, Any] | None = None,
    ) -> bool:
        if not self.is_connected:
            return False
        try:
            message = aio_pika.Message(
                body=body,
                content_type=content_type,
                headers=headers if headers is not None else {},
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            )
            assert self._exchange is not None
            await self._exchange.publish(message, routing_key=routing_key)
            return True
        except Exception as exc:  # noqa: BLE001 - publish failure means "go back offline"
            logger.warning("RabbitMQ publish failed: %s", exc)
            await self._reset()
            return False

    async def _reset(self) -> None:
        connection, self._connection = self._connection, None
        self._channel = None
        self._exchange = None
        if connection is not None and not connection.is_closed:
            try:
                await connection.close()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass

    async def close(self) -> None:
        await self._reset()
