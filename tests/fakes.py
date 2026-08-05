"""A duck-typed stand-in for RabbitMQPublisher, used by storage/worker tests
so they don't need a real broker."""
from __future__ import annotations


class FakePublisher:
    def __init__(self, *, start_connected: bool = True) -> None:
        self.is_connected = start_connected
        self.published: list[tuple[str, bytes, str]] = []
        self.connect_calls = 0
        self.fail_publish = False

    async def connect(self) -> bool:
        self.connect_calls += 1
        self.is_connected = True
        return True

    async def publish(
        self,
        routing_key: str,
        body: bytes,
        content_type: str,
        headers: dict[str, str] | None = None,
    ) -> bool:
        if not self.is_connected or self.fail_publish:
            return False
        self.published.append((routing_key, body, content_type))
        return True
