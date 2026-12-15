"""Kanal teslimatı: her kanal ``alert.routed`` konusuna abone olan bir Observer'dır.

* Kendi sınırlı kuyruğu ve worker görevi vardır → yavaş/çöken bir kanal ne ingest hattını ne de
  diğer kanalları bloklar.
* Zaman aşımı, yeniden deneme ve devre kesici asıl kanalın etrafına giydirilen katmanlardır
  (bkz. ``decorators.py`` ve ``circuit.py``); worker yalnızca katmanlanmış kanalı bir kez çağırır.
* Başarısız ya da kuyruğa sığmayan uyarılar dead-letter kuyruğuna (bellek + isteğe bağlı JSONL) gider.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import Notifier
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers.circuit import BreakerSettings, CircuitBreakerNotifier
from omnilog.notifiers.decorators import (
    DeliveryError,
    RetryingNotifier,
    RetryPolicy,
    Sleep,
    TimeoutNotifier,
    is_retryable,
    layers,
)
from omnilog.observability.metrics import OmniLogMetrics

logger = logging.getLogger("omnilog.alerts")
CIRCUIT_LEVEL = {"closed": 0.0, "half_open": 1.0, "open": 2.0}

__all__ = ["ChannelWorker", "DeadLetterQueue", "DeliveryResult", "RetryPolicy", "RoutedAlert", "Sleep", "build_delivery_stack"]


@dataclass(frozen=True)
class RoutedAlert:
    alert: AnomalyEvent
    channels: tuple[str, ...]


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


def build_delivery_stack(
    notifier: Notifier,
    channel: str,
    policy: RetryPolicy,
    *,
    breaker: BreakerSettings | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Sleep = asyncio.sleep,
    rng: Callable[[], float] = random.random,
    on_retry: Callable[[int, BaseException], None] | None = None,
    on_transition: Callable[[str, str, str], None] | None = None,
) -> Notifier:
    """Retry( Devre kesici( Zaman aşımı( kanal ) ) ). ``breaker=None`` ise devre kesici katmanı atlanır."""
    stack: Notifier = TimeoutNotifier(notifier, policy.timeout)
    if breaker is not None:
        stack = CircuitBreakerNotifier(stack, channel, breaker, clock=clock, on_transition=on_transition)
    return RetryingNotifier(stack, policy, sleep=sleep, rng=rng, on_retry=on_retry)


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
        breaker: BreakerSettings | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.notifier = notifier  # asıl kanal (Slack, webhook ...)
        self.policy = policy
        self.dlq = dlq
        self._metrics = metrics
        self._bus = bus
        self.stack = build_delivery_stack(
            notifier, name, policy, breaker=breaker, clock=clock, sleep=sleep, rng=rng,
            on_retry=self._on_retry, on_transition=self._on_transition,
        )
        self.breaker = next((n for n in _walk(self.stack) if isinstance(n, CircuitBreakerNotifier)), None)
        if self.breaker is not None:
            metrics.circuit_state.set(0.0, channel=name)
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

    def status(self) -> dict[str, Any]:
        """Panel için kanal özeti: tür, katmanlar, devre durumu, kuyruk."""
        info: dict[str, Any] = {
            "type": type(self.notifier).__name__,
            "layers": [type(n).__name__ for n in _walk(self.stack)],
            "queued": self.queue.qsize(),
        }
        if self.breaker is not None:
            info["circuit"] = self.breaker.snapshot()
        return info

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
        await self.stack.aclose()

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
        try:
            await self.stack.send(alert)
        except DeliveryError as exc:
            error = _describe(exc.cause)
            logger.warning(
                "uyarı gönderilemedi",
                extra={"channel": self.name, "attempt": exc.attempts, "error": error, "retryable": is_retryable(exc.cause)},
            )
            return await self._fail(alert, error, exc.attempts)
        self._metrics.alerts.inc(channel=self.name, status="sent")
        attempts = self.stack.last_attempts if isinstance(self.stack, RetryingNotifier) else 1
        await self._report(alert, "sent", attempts)
        return True

    def _on_retry(self, attempt: int, exc: BaseException) -> None:
        logger.warning(
            "uyarı gönderilemedi, yeniden denenecek",
            extra={"channel": self.name, "attempt": attempt, "error": _describe(exc)},
        )
        self._metrics.alert_retries.inc(channel=self.name)

    def _on_transition(self, channel: str, old: str, new: str) -> None:
        self._metrics.circuit_state.set(CIRCUIT_LEVEL[new], channel=channel)
        self._metrics.circuit_transitions.inc(channel=channel, to=new)
        log = logger.warning if new == "open" else logger.info
        log("devre kesici durumu değişti", extra={"channel": channel, "from": old, "to": new})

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


def _walk(notifier: Notifier) -> list[Notifier]:
    return list(layers(notifier))


def _describe(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return f"zaman aşımı ({type(exc).__name__})"
    return f"{type(exc).__name__}: {exc}"[:500]
