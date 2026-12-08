"""IngestService: ingest ile işleme arasındaki sınırlı ``asyncio.Queue`` (backpressure).

* ``try_submit_batch``: toplu istek ya tamamen kabul edilir ya da hiç (istemci tekrar denediğinde
  çift kayıt oluşmaz). Kuyrukta yer yoksa ``False`` döner → HTTP 429.
* ``submit``: yer açılana kadar bekler (TCP syslog/dosya takibi için doğal backpressure).
* Öz-döngü koruması: ``omnilog`` önekli kaynaklar ve ``omnilog_internal`` işaretli kayıtlar düşer.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass

from omnilog.core.bus import EventBus, Topics
from omnilog.core.models import LogEvent
from omnilog.observability.logging import INTERNAL_MARKER
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.parsers.factory import ParserFactory
from omnilog.pipeline.chain import Pipeline

logger = logging.getLogger("omnilog.ingest")
RESERVED_SOURCE_PREFIX = "omnilog"


@dataclass(slots=True, frozen=True)
class RawRecord:
    source: str
    raw: bytes | str
    content_type: str | None = None
    transport: str | None = None


def is_reserved_source(source: str) -> bool:
    return source.lower().startswith(RESERVED_SOURCE_PREFIX)


class IngestService:
    def __init__(
        self,
        factory: ParserFactory,
        pipeline: Pipeline,
        bus: EventBus,
        metrics: OmniLogMetrics,
        *,
        queue_size: int = 10_000,
        workers: int = 1,
    ) -> None:
        self.factory = factory
        self.pipeline = pipeline
        self._bus = bus
        self._metrics = metrics
        self.queue: asyncio.Queue[RawRecord] = asyncio.Queue(maxsize=queue_size)
        self.capacity = queue_size
        self._workers = workers
        self._tasks: list[asyncio.Task[None]] = []
        metrics.queue_capacity.set(queue_size)
        metrics.queue_depth.set_function(lambda: float(self.queue.qsize()))

    # --- Üretici tarafı --------------------------------------------------------------------------
    @property
    def free_slots(self) -> int:
        return self.capacity - self.queue.qsize()

    def try_submit_batch(self, records: Sequence[RawRecord]) -> bool:
        if len(records) > self.free_slots:
            for rec in records:
                self._metrics.events_dropped.inc(reason="queue_full")
            return False
        for rec in records:
            self.queue.put_nowait(rec)
            self._metrics.events_received.inc(source=rec.source)
        return True

    def try_submit(self, record: RawRecord) -> bool:
        return self.try_submit_batch((record,))

    async def submit(self, record: RawRecord) -> None:
        await self.queue.put(record)
        self._metrics.events_received.inc(source=record.source)

    # --- Tüketici tarafı -------------------------------------------------------------------------
    async def start(self) -> None:
        if self._tasks:
            return
        self._tasks = [
            asyncio.create_task(self._worker(), name=f"omnilog-ingest-{i}") for i in range(self._workers)
        ]

    async def stop(self, drain_timeout: float = 10.0) -> None:
        if not self._tasks:
            return
        try:
            await asyncio.wait_for(self.queue.join(), timeout=drain_timeout)
        except TimeoutError:
            logger.warning("ingest kuyruğu boşaltılamadı", extra={"pending": self.queue.qsize()})
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    async def drain(self) -> None:
        await self.queue.join()

    async def _worker(self) -> None:
        while True:
            record = await self.queue.get()
            try:
                await self.process(record)
            except Exception:  # işçi asla ölmemeli
                logger.exception("kayıt işlenemedi", extra={"source": record.source})
            finally:
                self.queue.task_done()

    async def process(self, record: RawRecord) -> LogEvent | None:
        started = time.perf_counter()
        if is_reserved_source(record.source):
            self._metrics.events_dropped.inc(reason="self_ingest")
            return None
        event = self.factory.parse(
            record.source, record.raw, content_type=record.content_type, transport=record.transport
        )
        if event is None:
            self._metrics.events_dropped.inc(reason="skipped")
            return None
        if event.attributes.get(INTERNAL_MARKER) is True:
            self._metrics.events_dropped.inc(reason="self_ingest")
            return None
        result = await self.pipeline.run(event)
        self._metrics.processing_seconds.observe(time.perf_counter() - started)
        if result is None:
            return None
        self._metrics.events_processed.inc(source=result.source)
        if self._bus.has_subscribers(Topics.LOG_PROCESSED):
            await self._bus.publish(Topics.LOG_PROCESSED, result)
        return result
