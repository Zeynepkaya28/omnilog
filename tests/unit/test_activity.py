from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from omnilog.core.bus import EventBus, Topics
from omnilog.core.models import AnomalyEvent, LogLevel, Severity
from omnilog.notifiers import ChannelWorker, DeadLetterQueue, RetryPolicy, RoutedAlert
from omnilog.notifiers.delivery import DeliveryResult
from omnilog.observability.activity import ActivityStore, StreamClient
from omnilog.observability.metrics import OmniLogMetrics
from tests.conftest import FakeClock, make_event


def anomaly(kind: str = "error_threshold", source: str = "payment-api") -> AnomalyEvent:
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    return AnomalyEvent(
        kind=kind, source=source, observed=7, threshold=5, window_start=now, window_end=now,
        severity=Severity.CRITICAL, samples=[{"message": "x"}],
    )


def make_store(metrics: OmniLogMetrics, clock: FakeClock | None = None, **kw: int) -> tuple[ActivityStore, EventBus]:
    bus = EventBus()
    store = ActivityStore(bus, metrics, clock=clock or FakeClock(), **kw)
    store.attach()
    return store, bus


def test_sample_computes_per_second_rates(metrics: OmniLogMetrics) -> None:
    clock = FakeClock()
    store, _ = make_store(metrics, clock)
    store.sample()  # ilk örnek yalnızca taban alır
    assert not store.series and store.current_rate() == 0.0
    metrics.events_received.inc(20, source="a")
    metrics.events_processed.inc(10, source="a")
    metrics.events_dropped.inc(4, reason="queue_full")
    clock.now += 2
    store.sample()
    assert store.series[-1] == {"t": 1002.0, "received": 10.0, "processed": 5.0, "dropped": 2.0}
    assert store.current_rate() == 5.0


async def test_logs_levels_and_queries(metrics: OmniLogMetrics) -> None:
    store, bus = make_store(metrics, max_logs=3)
    for i, (lvl, src) in enumerate([(LogLevel.INFO, "a"), (LogLevel.ERROR, "b"), (LogLevel.WARN, "a"), (LogLevel.ERROR, "a")]):
        await bus.publish(Topics.LOG_PROCESSED, make_event(f"msg {i} Timeout", level=lvl, source=src))
    assert len(store.logs) == 3  # sınırlı
    assert store.levels["ERROR"] == 2 and store.levels["INFO"] == 1
    assert [e.message for e in store.query_logs()] == ["msg 3 Timeout", "msg 2 Timeout", "msg 1 Timeout"]
    assert [e.message for e in store.query_logs(source="a", min_level=int(LogLevel.ERROR))] == ["msg 3 Timeout"]
    assert len(store.query_logs(text="timeout", limit=2)) == 2
    assert store.query_logs(text="nope") == []
    assert store.sources() == ["a", "b"]


async def test_anomaly_lifecycle(metrics: OmniLogMetrics) -> None:
    store, bus = make_store(metrics)
    a = anomaly()
    await bus.publish(Topics.ANOMALY_DETECTED, a)
    assert store.anomaly_list()[0]["status"] == "detected"
    await bus.publish(Topics.ALERT_ROUTED, RoutedAlert(a, ("slack", "email")))
    await bus.publish(Topics.ALERT_DELIVERED, DeliveryResult(str(a.id), "slack", "sent", 1))
    await bus.publish(Topics.ALERT_DELIVERED, DeliveryResult(str(a.id), "email", "failed", 5, "zaman aşımı"))
    await bus.publish(Topics.ALERT_DELIVERED, DeliveryResult("bilinmeyen", "email", "sent", 1))  # yok sayılır
    rec = store.anomaly_list()[0]
    assert rec["status"] == "routed"
    assert rec["channels"] == {
        "slack": {"status": "sent", "attempts": 1, "error": ""},
        "email": {"status": "failed", "attempts": 5, "error": "zaman aşımı"},
    }
    b = anomaly()
    await bus.publish(Topics.ALERT_ROUTED, RoutedAlert(b, ()))  # algılanma olayından önce gelse de kayıt açılır
    c = anomaly()
    await bus.publish(Topics.ALERT_SUPPRESSED, c)
    statuses = [r["status"] for r in store.anomaly_list()]
    assert statuses == ["suppressed", "unrouted", "routed"]
    assert store.suppressed_total == 1


async def test_anomalies_are_bounded(metrics: OmniLogMetrics) -> None:
    store, bus = make_store(metrics, max_anomalies=10)
    first = anomaly()
    await bus.publish(Topics.ANOMALY_DETECTED, first)
    for _ in range(12):
        await bus.publish(Topics.ANOMALY_DETECTED, anomaly())
    assert len(store.anomalies) == 10 and len(store.anomaly_list(limit=3)) == 3
    # Atılan kayda gelen teslim sonucu sessizce yok sayılır.
    await bus.publish(Topics.ALERT_DELIVERED, DeliveryResult(str(first.id), "slack", "sent", 1))
    assert all(r["id"] != str(first.id) for r in store.anomaly_list())


async def test_stream_clients_get_logs_and_updates(metrics: OmniLogMetrics) -> None:
    store, bus = make_store(metrics, stream_buffer=2)
    await bus.publish(Topics.ANOMALY_DETECTED, anomaly())  # istemci yokken yayın yapılmaz
    client = store.open_stream()
    assert store.stream_count == 1
    for i in range(3):
        await bus.publish(Topics.LOG_PROCESSED, make_event(f"m{i}"))
    await bus.publish(Topics.ANOMALY_DETECTED, anomaly())
    assert client.wakeup.is_set()
    logs, updates, missed = client.drain()
    assert [e.message for e in logs] == ["m1", "m2"] and missed == 1
    assert updates[0]["type"] == "anomaly" and updates[0]["data"]["kind"] == "error_threshold"
    assert not client.wakeup.is_set() and client.drain() == ([], [], 0)
    store.close_stream(client)
    assert store.stream_count == 0


async def test_start_stop_sampler(metrics: OmniLogMetrics) -> None:
    store, _ = make_store(metrics)
    await store.start(interval=0.01)
    await store.start(interval=0.01)  # idempotent
    await asyncio.sleep(0.05)
    await store.stop()
    await store.stop()
    assert len(store.series) >= 1


async def test_stream_without_logs_gets_only_updates(metrics: OmniLogMetrics) -> None:
    store, bus = make_store(metrics)
    client = store.open_stream(include_logs=False)
    await bus.publish(Topics.LOG_PROCESSED, make_event("m"))
    assert not client.wakeup.is_set()
    await bus.publish(Topics.ANOMALY_DETECTED, anomaly())
    logs, updates, _ = client.drain()
    assert logs == [] and len(updates) == 1


def test_stream_client_counts_missed() -> None:
    c = StreamClient(1)
    c.push_log(make_event("a"))
    c.push_log(make_event("b"))
    assert c.missed == 1


async def test_channel_worker_reports_delivery_results(metrics: OmniLogMetrics) -> None:
    bus = EventBus()
    results: list[DeliveryResult] = []

    async def on(r: DeliveryResult) -> None:
        results.append(r)

    bus.subscribe(Topics.ALERT_DELIVERED, on)

    class Ok:
        async def send(self, alert: AnomalyEvent) -> None:
            return None

        async def aclose(self) -> None:
            return None

    w = ChannelWorker("ok", Ok(), RetryPolicy(), DeadLetterQueue(), metrics, bus=bus, queue_size=1)
    a = anomaly()
    assert await w.deliver(a) is True
    assert results[-1] == DeliveryResult(str(a.id), "ok", "sent", 1)
    w.enqueue(anomaly())
    await w.on_routed(RoutedAlert(anomaly(), ("ok",)))  # kuyruk dolu → başarısız raporu
    assert results[-1].status == "failed" and results[-1].error == "kanal kuyruğu dolu"
