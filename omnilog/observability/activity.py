"""ActivityStore: panelin okuduğu, bellek sınırlı canlı durum.

``EventBus``'a abone olan bir Observer'dır; işleme hattına hiçbir şey eklemez. Tuttukları:

* son ``max_logs`` işlenmiş (maskelenmiş) olay,
* son ``max_anomalies`` anomali ve her birinin yaşam döngüsü (yönlendirildi / gönderildi /
  başarısız / susturuldu / yönlendirilmedi),
* saniyelik hız serisi (alınan / işlenen / düşen) — son ``series_points`` örnek,
* canlı akış (SSE) istemcileri: her istemcinin kendi sınırlı tamponu vardır; yavaş bir tarayıcı
  hattı yavaşlatamaz, yalnızca kendi tamponundaki en eski olayları kaybeder.

Panel yalnızca pipeline'dan *çıkmış* olayları görür; maskelenmemiş veri buraya hiç ulaşmaz.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter as TallyCounter
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from omnilog.core.bus import EventBus, Topics
from omnilog.core.models import AnomalyEvent, LogEvent
from omnilog.notifiers.delivery import DeliveryResult, RoutedAlert
from omnilog.observability.metrics import OmniLogMetrics


@dataclass
class AnomalyRecord:
    anomaly: AnomalyEvent
    status: str = "detected"  # detected | routed | unrouted | suppressed
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = self.anomaly.to_dict()
        data["status"] = self.status
        data["channels"] = self.channels
        return data


class StreamClient:
    """Tek bir canlı akış aboneliği."""

    def __init__(self, max_buffer: int, *, include_logs: bool = True) -> None:
        self.include_logs = include_logs
        self.logs: deque[LogEvent] = deque(maxlen=max_buffer)
        self.updates: deque[dict[str, Any]] = deque(maxlen=200)
        self.missed = 0
        self.wakeup = asyncio.Event()

    def push_log(self, event: LogEvent) -> None:
        if not self.include_logs:
            return
        if len(self.logs) == self.logs.maxlen:
            self.missed += 1
        self.logs.append(event)
        self.wakeup.set()

    def push_update(self, update: dict[str, Any]) -> None:
        self.updates.append(update)
        self.wakeup.set()

    def drain(self) -> tuple[list[LogEvent], list[dict[str, Any]], int]:
        logs, updates, missed = list(self.logs), list(self.updates), self.missed
        self.logs.clear()
        self.updates.clear()
        self.missed = 0
        self.wakeup.clear()
        return logs, updates, missed


class ActivityStore:
    def __init__(
        self,
        bus: EventBus,
        metrics: OmniLogMetrics,
        *,
        max_logs: int = 1000,
        max_anomalies: int = 200,
        series_points: int = 300,
        stream_buffer: int = 500,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._bus = bus
        self._metrics = metrics
        self._clock = clock
        self.logs: deque[LogEvent] = deque(maxlen=max_logs)
        self.anomalies: deque[AnomalyRecord] = deque(maxlen=max_anomalies)
        self._by_id: dict[str, AnomalyRecord] = {}
        self.levels: TallyCounter[str] = TallyCounter()
        self.suppressed_total = 0
        self.series: deque[dict[str, float]] = deque(maxlen=series_points)
        self._last_totals: tuple[float, float, float, float] | None = None
        self._clients: set[StreamClient] = set()
        self._stream_buffer = stream_buffer
        self._task: asyncio.Task[None] | None = None

    # --- yaşam döngüsü ---------------------------------------------------------------------------
    def attach(self) -> None:
        self._bus.subscribe(Topics.LOG_PROCESSED, self._on_log)
        self._bus.subscribe(Topics.ANOMALY_DETECTED, self._on_anomaly)
        self._bus.subscribe(Topics.ALERT_ROUTED, self._on_routed)
        self._bus.subscribe(Topics.ALERT_DELIVERED, self._on_delivered)
        self._bus.subscribe(Topics.ALERT_SUPPRESSED, self._on_suppressed)

    async def start(self, interval: float = 1.0) -> None:
        if self._task is None:
            self.sample()
            self._task = asyncio.create_task(self._sampler(interval), name="omnilog-activity-sampler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _sampler(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            self.sample()

    # --- hız serisi ------------------------------------------------------------------------------
    def sample(self) -> None:
        """Sayaçların toplamını alır; bir önceki örnekle farkından saniyelik hız üretir."""
        now = self._clock()
        totals = (
            now,
            self._metrics.events_received.total(),
            self._metrics.events_processed.total(),
            self._metrics.events_dropped.total(),
        )
        prev = self._last_totals
        self._last_totals = totals
        if prev is None:
            return
        dt = max(now - prev[0], 1e-6)
        self.series.append(
            {
                "t": round(now, 3),
                "received": max(0.0, (totals[1] - prev[1]) / dt),
                "processed": max(0.0, (totals[2] - prev[2]) / dt),
                "dropped": max(0.0, (totals[3] - prev[3]) / dt),
            }
        )

    def current_rate(self, window: int = 5) -> float:
        recent = list(self.series)[-window:]
        return sum(p["processed"] for p in recent) / len(recent) if recent else 0.0

    # --- abonelik geri çağrıları -----------------------------------------------------------------
    async def _on_log(self, event: LogEvent) -> None:
        self.logs.append(event)
        self.levels[event.level.name] += 1
        for client in self._clients:
            client.push_log(event)

    async def _on_anomaly(self, anomaly: AnomalyEvent) -> None:
        self._broadcast("anomaly", self._record_for(anomaly))

    def _record_for(self, anomaly: AnomalyEvent) -> AnomalyRecord:
        """Kaydı bulur ya da oluşturur (abonelerin çalışma sırasından bağımsız)."""
        existing = self._by_id.get(str(anomaly.id))
        if existing is not None:
            return existing
        if len(self.anomalies) == self.anomalies.maxlen:
            evicted = self.anomalies[0]
            self._by_id.pop(str(evicted.anomaly.id), None)
        record = AnomalyRecord(anomaly)
        self.anomalies.append(record)
        self._by_id[str(anomaly.id)] = record
        return record

    async def _on_routed(self, routed: RoutedAlert) -> None:
        record = self._record_for(routed.alert)
        record.status = "routed" if routed.channels else "unrouted"
        for channel in routed.channels:
            record.channels[channel] = {"status": "pending", "attempts": 0, "error": ""}
        self._broadcast("anomaly", record)

    async def _on_delivered(self, result: DeliveryResult) -> None:
        record = self._by_id.get(result.alert_id)
        if record is None:
            return
        record.channels[result.channel] = {
            "status": result.status,
            "attempts": result.attempts,
            "error": result.error,
        }
        self._broadcast("anomaly", record)

    async def _on_suppressed(self, anomaly: AnomalyEvent) -> None:
        self.suppressed_total += 1
        record = self._record_for(anomaly)
        record.status = "suppressed"
        self._broadcast("anomaly", record)

    def _broadcast(self, kind: str, record: AnomalyRecord) -> None:
        if not self._clients:
            return
        payload = {"type": kind, "data": record.to_dict()}
        for client in self._clients:
            client.push_update(payload)

    # --- canlı akış ------------------------------------------------------------------------------
    def open_stream(self, *, include_logs: bool = True) -> StreamClient:
        client = StreamClient(self._stream_buffer, include_logs=include_logs)
        self._clients.add(client)
        return client

    def close_stream(self, client: StreamClient) -> None:
        self._clients.discard(client)

    @property
    def stream_count(self) -> int:
        return len(self._clients)

    # --- sorgular --------------------------------------------------------------------------------
    def query_logs(
        self,
        *,
        source: str | None = None,
        min_level: int | None = None,
        text: str | None = None,
        limit: int = 200,
    ) -> list[LogEvent]:
        needle = text.lower() if text else None
        out: list[LogEvent] = []
        for event in reversed(self.logs):
            if source and event.source != source:
                continue
            if min_level is not None and event.level < min_level:
                continue
            if needle and needle not in event.message.lower():
                continue
            out.append(event)
            if len(out) >= limit:
                break
        return out

    def anomaly_list(self, limit: int = 200) -> list[dict[str, Any]]:
        return [r.to_dict() for r in list(self.anomalies)[-limit:][::-1]]

    def sources(self) -> list[str]:
        return sorted({e.source for e in self.logs})
