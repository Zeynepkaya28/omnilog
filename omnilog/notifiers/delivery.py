"""Kanal teslimatı: her kanal ``alert.routed`` konusuna abone olan bir Observer'dır.

* Kendi sınırlı kuyruğu ve worker görevi vardır → yavaş/çöken bir kanal ne ingest hattını ne de
  diğer kanalları bloklar.
* Üstel geri çekilmeli yeniden deneme (en fazla 5 deneme, jitter), deneme başına zaman aşımı.
* Başarısız ya da kuyruğa sığmayan uyarılar dead-letter kuyruğuna (bellek + isteğe bağlı JSONL) gider.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.models import AnomalyEvent
from omnilog.observability.metrics import OmniLogMetrics

logger = logging.getLogger("omnilog.alerts")
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class RoutedAlert:
    alert: AnomalyEvent
    channels: tuple[str, ...]


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 0.5
    max_delay: float = 30.0
    timeout: float = 10.0
    jitter: bool = True

    def backoff(self, attempt: int, rng: Callable[[], float] = random.random) -> float:
        delay: float = min(self.max_delay, self.base_delay * (2.0 ** (attempt - 1)))
        return delay * (0.5 + rng() / 2) if self.jitter else delay


class DeadLetterQueue:
    def __init__(self, max_items: int = 1000, path: str | None = None, metrics: OmniLogMetrics | None = None) -> None:
        self.items: deque[dict[str, Any]] = deque(maxlen=max_items)
        self._path = Path(path) if path else None
        self._metrics = metrics

    def put(self, channel: str, alert: AnomalyEvent, error: str, attempts: int) -> None:
        entry = {
            "channel": channel,
            "error": error,
            "attempts": attempts,
            "failed_at": datetime.now(timezone.utc).isoformat(),
            "alert": alert.to_dict(),
        }
        self.items.append(entry)
        if self._metrics is not None:
            self._metrics.dead_letters.inc(channel=channel)
        logger.error("uyarı dead-letter kuyruğuna alındı", extra={"channel": channel, "error": error})
        if self._path is not None:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
            except OSError:
                logger.exception("DLQ dosyasına yazılamadı")

    def __len__(self) -> int:
        return len(self.items)


@dataclass(frozen=True)
class DeliveryResult:
    """``alert.delivered`` konusunda yayınlanır (panel ve denetim için)."""

    alert_id: str
    channel: str
    status: str  # "sent" | "failed"
    attempts: int
    error: str = ""


class ChannelWorker:
    def __init__(
        self,
        name: str,
        notifier: Notifier,
        policy: RetryPolicy,
        dlq: DeadLetterQueue,
        metrics: OmniLogMetrics,
        *,
        queue_size: int = 1000,
        sleep: Sleep = asyncio.sleep,
        rng: Callable[[], float] = random.random,
        bus: EventBus | None = None,
    ) -> None:
        self.name = name
        self.notifier = notifier
        self.policy = policy
        self.dlq = dlq
        self._metrics = metrics
        self._sleep = sleep
        self._rng = rng
        self._bus = bus
        self.queue: asyncio.Queue[AnomalyEvent] = asyncio.Queue(maxsize=queue_size)
        self._task: asyncio.Task[None] | None = None

    # Observer callback
    async def on_routed(self, routed: RoutedAlert) -> None:
        if self.name in routed.channels and not self.enqueue(routed.alert):
            await self._report(routed.alert, "failed", 0, "kanal kuyruğu dolu")

    def enqueue(self, alert: AnomalyEvent) -> bool:
        try:
            self.queue.put_nowait(alert)
        except asyncio.QueueFull:
            self.dlq.put(self.name, alert, "kanal kuyruğu dolu", attempts=0)
            return False
        return True

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"omnilog-channel-{self.name}")

    async def stop(self, drain_timeout: float = 5.0) -> None:
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self.queue.join(), timeout=drain_timeout)
        except TimeoutError:
            logger.warning("kanal kuyruğu boşaltılamadı", extra={"channel": self.name, "pending": self.queue.qsize()})
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        await self.notifier.aclose()

    async def _run(self) -> None:
        while True:
            alert = await self.queue.get()
            try:
                await self.deliver(alert)
            except Exception:  # pragma: no cover - deliver kendi hatalarını yakalar
                logger.exception("beklenmeyen teslimat hatası", extra={"channel": self.name})
            finally:
                self.queue.task_done()

    async def deliver(self, alert: AnomalyEvent) -> bool:
        p = self.policy
        last_error = ""
        for attempt in range(1, p.max_attempts + 1):
            try:
                await asyncio.wait_for(self.notifier.send(alert), timeout=p.timeout)
            except Exception as exc:
                last_error = _describe(exc)
                retryable = _is_retryable(exc)
                logger.warning(
                    "uyarı gönderilemedi",
                    extra={"channel": self.name, "attempt": attempt, "error": last_error, "retryable": retryable},
                )
                if not retryable:
                    return await self._fail(alert, last_error, attempt)
                if attempt < p.max_attempts:
                    self._metrics.alert_retries.inc(channel=self.name)
                    await self._sleep(p.backoff(attempt, self._rng))
                continue
            self._metrics.alerts.inc(channel=self.name, status="sent")
            await self._report(alert, "sent", attempt)
            return True
        return await self._fail(alert, last_error, p.max_attempts)

    async def _fail(self, alert: AnomalyEvent, error: str, attempts: int) -> bool:
        self._metrics.alerts.inc(channel=self.name, status="failed")
        self.dlq.put(self.name, alert, error, attempts)
        await self._report(alert, "failed", attempts, error)
        return False

    async def _report(self, alert: AnomalyEvent, status: str, attempts: int, error: str = "") -> None:
        if self._bus is not None:
            await self._bus.publish(
                Topics.ALERT_DELIVERED, DeliveryResult(str(alert.id), self.name, status, attempts, error)
            )



def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, NotifierError):
        return exc.retryable
    return True  # zaman aşımı, ağ hataları, bilinmeyen hatalar


def _describe(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return f"zaman aşımı ({type(exc).__name__})"
    return f"{type(exc).__name__}: {exc}"[:500]
