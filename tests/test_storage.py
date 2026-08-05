from __future__ import annotations

import json

from tests.fakes import FakePublisher
from webhook2rabbitmq.events import (
    DEFAULT_CLOUDEVENTS_CONTENT_TYPE,
    build_cloud_event,
    to_rabbitmq_message,
)
from webhook2rabbitmq.schemas import AppMetadata, RouteConfig, StorageConfig
from webhook2rabbitmq.storage import SpoolStorage


def _storage(tmp_path, **overrides) -> SpoolStorage:
    config = StorageConfig(data_dir=str(tmp_path / "spool"), **overrides)
    return SpoolStorage(config)


def test_spool_writes_a_file_and_no_leftover_tmp(tmp_path):
    storage = _storage(tmp_path)
    path = storage.spool("route.a", "application/cloudevents+json", b'{"hello": "world"}')

    assert path.exists()
    assert storage.pending_count() == 1
    assert list(path.parent.glob("*.tmp")) == []


def test_pending_files_are_sorted_by_receipt_order(tmp_path):
    storage = _storage(tmp_path)
    for i in range(3):
        storage.spool(f"route.{i}", "application/cloudevents+json", f'{{"n": {i}}}'.encode())

    bodies = [json.loads(p.read_text())["event"]["n"] for p in storage.pending_files()]
    assert bodies == [0, 1, 2]


async def test_flush_publishes_and_removes_files(tmp_path):
    storage = _storage(tmp_path)
    storage.spool("route.a", "application/cloudevents+json", b'{"n": 1}')
    storage.spool("route.b", "application/cloudevents+json", b'{"n": 2}')

    publisher = FakePublisher(start_connected=True)
    flushed = await storage.flush(publisher)

    assert flushed == 2
    assert storage.pending_count() == 0
    assert [rk for rk, _, _ in publisher.published] == ["route.a", "route.b"]


async def test_flush_stops_at_first_failure_preserving_order(tmp_path):
    storage = _storage(tmp_path)
    storage.spool("route.a", "application/cloudevents+json", b'{"n": 1}')
    storage.spool("route.b", "application/cloudevents+json", b'{"n": 2}')

    publisher = FakePublisher(start_connected=False)
    flushed = await storage.flush(publisher)

    assert flushed == 0
    assert storage.pending_count() == 2


def test_corrupt_spool_file_is_quarantined_not_retried_forever(tmp_path):
    storage = _storage(tmp_path)
    bad_file = storage._dir / "00000000000000000001_bad.json"
    bad_file.write_text("not json")

    import asyncio

    publisher = FakePublisher(start_connected=True)
    asyncio.run(storage.flush(publisher))

    assert not bad_file.exists()
    assert list(storage._dir.glob("*.corrupt"))


async def test_replayed_event_keeps_its_original_receipt_time(tmp_path):
    """The whole point of spooling: RabbitMQ being down must not shift 'time'."""
    storage = _storage(tmp_path)
    route = RouteConfig(name="demo", path="/webhooks/demo", type="com.example.demo")
    event = build_cloud_event(route, AppMetadata(), {"x": 1}, "application/json")
    message = to_rabbitmq_message(event)
    original_time = json.loads(message.body)["time"]

    storage.spool("demo", message.content_type or DEFAULT_CLOUDEVENTS_CONTENT_TYPE, message.body)

    publisher = FakePublisher(start_connected=True)
    await storage.flush(publisher)

    _, replayed_body, _ = publisher.published[0]
    assert json.loads(replayed_body)["time"] == original_time
