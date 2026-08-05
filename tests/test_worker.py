from __future__ import annotations

import asyncio

from tests.fakes import FakePublisher
from webhook2rabbitmq.schemas import StorageConfig
from webhook2rabbitmq.storage import SpoolStorage
from webhook2rabbitmq.worker import RetryWorker


async def test_worker_connects_and_flushes_once_publisher_is_reachable(tmp_path):
    config = StorageConfig(data_dir=str(tmp_path), flush_interval_seconds=0.05)
    storage = SpoolStorage(config)
    storage.spool("route.a", "application/cloudevents+json", b'{"n": 1}')

    publisher = FakePublisher(start_connected=False)
    worker = RetryWorker(publisher, storage, config)

    worker.start()
    try:
        for _ in range(50):
            if storage.pending_count() == 0:
                break
            await asyncio.sleep(0.02)
    finally:
        await worker.stop()

    assert storage.pending_count() == 0
    assert publisher.connect_calls >= 1
    assert publisher.published == [("route.a", b'{"n": 1}', "application/cloudevents+json")]
