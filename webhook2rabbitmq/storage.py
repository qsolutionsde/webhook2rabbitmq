"""On-disk fallback spool used while RabbitMQ is unreachable.

Each spooled message is a small JSON envelope (routing key + content type +
the already-built CloudEvent, 'time' included) written atomically so a crash
mid-write can't leave a half-written file behind. Filenames use a monotonic
sequence prefix so flushing replays them in receipt order.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import uuid
from pathlib import Path

from webhook2rabbitmq.rabbitmq import Publisher
from webhook2rabbitmq.schemas import StorageConfig

logger = logging.getLogger(__name__)

_SEQ_PREFIX = re.compile(r"^(\d+)_")


class SpoolStorage:
    def __init__(self, config: StorageConfig) -> None:
        self._dir = Path(config.data_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._batch_size = config.flush_batch_size
        self._lock = threading.Lock()
        self._seq = self._max_existing_seq()

    def _max_existing_seq(self) -> int:
        max_seq = 0
        for path in self._dir.glob("*.json"):
            match = _SEQ_PREFIX.match(path.name)
            if match:
                max_seq = max(max_seq, int(match.group(1)))
        return max_seq

    def _next_filename(self) -> str:
        with self._lock:
            self._seq += 1
            seq = self._seq
        return f"{seq:020d}_{uuid.uuid4().hex}.json"

    def spool(self, routing_key: str, content_type: str, body: bytes) -> Path:
        path = self._dir / self._next_filename()
        envelope = {
            "routing_key": routing_key,
            "content_type": content_type,
            "event": json.loads(body),
        }

        tmp_path = path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(envelope))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)

        dir_fd = os.open(self._dir, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

        logger.info("Spooled event to disk: %s", path.name)
        return path

    def pending_files(self) -> list[Path]:
        return sorted(self._dir.glob("*.json"))

    def pending_count(self) -> int:
        return len(self.pending_files())

    async def flush(self, publisher: Publisher) -> int:
        """Replay spooled events to RabbitMQ in receipt order.

        Stops at the first publish failure (RabbitMQ dropped again) so
        ordering is preserved instead of skipping ahead.
        """
        flushed = 0
        for path in self.pending_files()[: self._batch_size]:
            try:
                envelope = json.loads(path.read_text(encoding="utf-8"))
                routing_key = envelope["routing_key"]
                content_type = envelope["content_type"]
                event = envelope["event"]
                if not isinstance(routing_key, str) or not isinstance(content_type, str):
                    raise ValueError("Invalid spool envelope metadata")
                if not isinstance(event, dict):
                    raise ValueError("Invalid spool event")
                body = json.dumps(event).encode("utf-8")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logger.error("Dropping unreadable spool file %s: %s", path.name, exc)
                path.rename(path.with_suffix(".corrupt"))
                continue

            ok = await publisher.publish(
                routing_key, body, content_type
            )
            if not ok:
                break

            path.unlink(missing_ok=True)
            flushed += 1

        if flushed:
            logger.info("Flushed %d spooled event(s) to RabbitMQ", flushed)
        return flushed
