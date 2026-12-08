"""Uygulama içi olay veri yolu — Observer / Pub-Sub deseni.

Yayıncılar (pipeline, dedektörler) kimin dinlediğini bilmez; aboneler (uyarı kanalları, metrikler)
birbirinden habersizdir. ``publish`` her aboneyi ayrı bir ``try`` içinde çalıştırır: bir abonenin
istisnası diğerlerini ve yayıncıyı etkilemez. Uzun süren işler (HTTP çağrısı) abonelerin kendi
kuyruklarında yapılır; böylece ``publish`` ingest hattını bloklamaz.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

Handler = Callable[[Any], Awaitable[None]]

logger = logging.getLogger("omnilog.bus")


class Topics:
    LOG_PROCESSED = "log.processed"
    ANOMALY_DETECTED = "anomaly.detected"
    PIPELINE_ERROR = "pipeline.error"
    ALERT_ROUTED = "alert.routed"
    ALERT_DELIVERED = "alert.delivered"
    ALERT_SUPPRESSED = "alert.suppressed"


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[Handler]] = {}
        self.handler_errors = 0

    def subscribe(self, topic: str, handler: Handler) -> Callable[[], None]:
        """Aboneliği ekler ve aboneliği iptal eden bir fonksiyon döner."""
        self._subscribers.setdefault(topic, []).append(handler)

        def unsubscribe() -> None:
            handlers = self._subscribers.get(topic, [])
            if handler in handlers:
                handlers.remove(handler)

        return unsubscribe

    def has_subscribers(self, topic: str) -> bool:
        return bool(self._subscribers.get(topic))

    async def publish(self, topic: str, event: Any) -> None:
        handlers = self._subscribers.get(topic)
        if not handlers:
            return
        if len(handlers) == 1:
            await self._invoke(handlers[0], topic, event)
            return
        await asyncio.gather(*(self._invoke(h, topic, event) for h in list(handlers)))

    async def _invoke(self, handler: Handler, topic: str, event: Any) -> None:
        try:
            await handler(event)
        except Exception:  # izolasyon: bir abone diğerlerini düşürmemeli
            self.handler_errors += 1
            logger.exception("abone hata verdi", extra={"topic": topic})
