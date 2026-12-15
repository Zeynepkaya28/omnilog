"""Decorator katmanları (zaman aşımı, yeniden deneme) ve State tabanlı devre kesici."""

from __future__ import annotations

import asyncio

import pytest

from omnilog.config import ConfigError, load_config_text
from omnilog.config.schema import CircuitBreakerConfig
from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers import (
    BreakerSettings,
    ChannelWorker,
    CircuitBreakerNotifier,
    CircuitOpenError,
    DeadLetterQueue,
    DeliveryError,
    RetryingNotifier,
    RetryPolicy,
    TimeoutNotifier,
    build_delivery_stack,
)
from omnilog.notifiers.decorators import innermost, layers
from omnilog.observability.metrics import OmniLogMetrics
from tests.conftest import FakeClock
from tests.unit.test_notifiers import Sleeps, anomaly


class Scripted(Notifier):
    """Sırayla verilen sonuçları üretir: ``None`` başarı, istisna ise o hata."""

    def __init__(self, *outcomes: BaseException | None, default: BaseException | None = None) -> None:
        self.outcomes = list(outcomes)
        self.default = default
        self.calls = 0
        self.closed = False

    async def send(self, alert: AnomalyEvent) -> None:
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else self.default
        if outcome is not None:
            raise outcome

    async def aclose(self) -> None:
        self.closed = True


DOWN = NotifierError("HTTP 503", retryable=True)
BAD_REQUEST = NotifierError("HTTP 400", retryable=False)
POLICY = RetryPolicy(max_attempts=5, base_delay=0.5, max_delay=4, timeout=1, jitter=False)


def breaker(inner: Notifier, clock: FakeClock, threshold: int = 3, reset: float = 60, log: list[tuple[str, str]] | None = None) -> CircuitBreakerNotifier:
    def record(channel: str, old: str, new: str) -> None:
        if log is not None:
            log.append((old, new))

    return CircuitBreakerNotifier(inner, "slack", BreakerSettings(threshold, reset), clock=clock, on_transition=record)


# --- Decorator -------------------------------------------------------------------------------


async def test_retrying_notifier_retries_then_succeeds() -> None:
    inner, sleeps = Scripted(DOWN, DOWN, None), Sleeps()
    retried: list[int] = []
    n = RetryingNotifier(inner, POLICY, sleep=sleeps, on_retry=lambda attempt, exc: retried.append(attempt))
    await n.send(anomaly())
    assert inner.calls == 3 and n.last_attempts == 3
    assert sleeps.delays == [0.5, 1.0] and retried == [1, 2]


async def test_retrying_notifier_stops_on_non_retryable() -> None:
    inner = Scripted(BAD_REQUEST)
    n = RetryingNotifier(inner, POLICY, sleep=Sleeps())
    with pytest.raises(DeliveryError) as info:
        await n.send(anomaly())
    assert info.value.attempts == 1 and info.value.cause is BAD_REQUEST and inner.calls == 1


async def test_timeout_notifier_raises_timeout() -> None:
    class Hangs(Notifier):
        async def send(self, alert: AnomalyEvent) -> None:
            await asyncio.sleep(10)

    with pytest.raises(TimeoutError):
        await TimeoutNotifier(Hangs(), 0.01).send(anomaly())


async def test_stack_order_and_close_reaches_base() -> None:
    base = Scripted()
    stack = build_delivery_stack(base, "slack", POLICY, breaker=BreakerSettings())
    assert [type(n).__name__ for n in layers(stack)] == [
        "RetryingNotifier", "CircuitBreakerNotifier", "TimeoutNotifier", "Scripted",
    ]
    assert innermost(stack) is base
    no_breaker = build_delivery_stack(base, "slack", POLICY)
    assert [type(n).__name__ for n in layers(no_breaker)] == ["RetryingNotifier", "TimeoutNotifier", "Scripted"]
    await stack.aclose()
    assert base.closed


# --- State: devre kesici -----------------------------------------------------------------------


async def test_breaker_opens_after_consecutive_failures(clock: FakeClock) -> None:
    log: list[tuple[str, str]] = []
    inner = Scripted(default=DOWN)
    cb = breaker(inner, clock, threshold=3, log=log)
    for _ in range(3):
        with pytest.raises(NotifierError):
            await cb.send(anomaly())
    assert cb.state.name == "open" and log == [("closed", "open")]
    with pytest.raises(CircuitOpenError) as info:
        await cb.send(anomaly())
    assert inner.calls == 3  # açıkken kanal hiç çağrılmaz
    assert info.value.retryable is False and info.value.retry_in == 60
    assert cb.snapshot() == {"state": "open", "failure_threshold": 3, "retry_in": 60.0}


async def test_success_resets_failure_count(clock: FakeClock) -> None:
    cb = breaker(Scripted(DOWN, DOWN, None, DOWN, DOWN), clock, threshold=3)
    for _ in range(5):
        try:
            await cb.send(anomaly())
        except NotifierError:
            pass
    assert cb.state.name == "closed" and cb.snapshot()["failures"] == 2


async def test_half_open_trial_success_closes(clock: FakeClock) -> None:
    log: list[tuple[str, str]] = []
    inner = Scripted(DOWN, None)
    cb = breaker(inner, clock, threshold=1, reset=30, log=log)
    with pytest.raises(NotifierError):
        await cb.send(anomaly())
    clock.advance(29)
    with pytest.raises(CircuitOpenError):
        await cb.send(anomaly())
    clock.advance(1)
    await cb.send(anomaly())  # süre doldu → yarı açık → deneme başarılı
    assert cb.state.name == "closed"
    assert log == [("closed", "open"), ("open", "half_open"), ("half_open", "closed")]


async def test_half_open_trial_failure_reopens(clock: FakeClock) -> None:
    cb = breaker(Scripted(default=DOWN), clock, threshold=1, reset=30)
    with pytest.raises(NotifierError):
        await cb.send(anomaly())
    clock.advance(30)
    with pytest.raises(NotifierError):
        await cb.send(anomaly())
    assert cb.state.name == "open"
    with pytest.raises(CircuitOpenError):
        await cb.send(anomaly())  # bekleme süresi yeniden başladı


async def test_half_open_allows_a_single_trial(clock: FakeClock) -> None:
    gate = asyncio.Event()

    class Slow(Notifier):
        async def send(self, alert: AnomalyEvent) -> None:
            await gate.wait()

    cb = breaker(Slow(), clock, threshold=1, reset=10)
    cb.transition(cb.state)  # aynı duruma geçiş dinleyiciyi tetiklemez
    from omnilog.notifiers.circuit import OpenState

    cb.transition(OpenState(clock() - 10))
    trial = asyncio.create_task(cb.send(anomaly()))
    await asyncio.sleep(0)
    assert cb.state.name == "half_open" and cb.snapshot()["state"] == "half_open"
    with pytest.raises(CircuitOpenError):
        await cb.send(anomaly())  # ikinci çağrı deneme bitene kadar bekletilmez, reddedilir
    gate.set()
    await trial
    assert cb.state.name == "closed"


async def test_client_errors_do_not_trip_breaker(clock: FakeClock) -> None:
    cb = breaker(Scripted(default=BAD_REQUEST), clock, threshold=2)
    for _ in range(5):
        with pytest.raises(NotifierError):
            await cb.send(anomaly())
    assert cb.state.name == "closed"


async def test_client_error_in_half_open_closes(clock: FakeClock) -> None:
    cb = breaker(Scripted(DOWN, BAD_REQUEST), clock, threshold=1, reset=5)
    with pytest.raises(NotifierError):
        await cb.send(anomaly())
    clock.advance(5)
    with pytest.raises(NotifierError):
        await cb.send(anomaly())  # 400: kanal yanıt veriyor → devre kapanır
    assert cb.state.name == "closed"


# --- Worker ile birlikte ------------------------------------------------------------------------


async def test_worker_stops_retrying_when_circuit_opens(clock: FakeClock) -> None:
    metrics, sleeps = OmniLogMetrics(), Sleeps()
    inner = Scripted(default=DOWN)
    w = ChannelWorker(
        "slack", inner, POLICY, DeadLetterQueue(metrics=metrics), metrics,
        sleep=sleeps, breaker=BreakerSettings(failure_threshold=2, reset_seconds=60), clock=clock,
    )
    assert metrics.circuit_state.value(channel="slack") == 0
    assert await w.deliver(anomaly()) is False
    # 2 gerçek deneme devreyi açtı; 3. deneme bekletilmeden reddedildi (5 deneme yerine)
    assert inner.calls == 2 and sleeps.delays == [0.5, 1.0]
    assert w.dlq.items[-1]["attempts"] == 3 and "devre açık" in w.dlq.items[-1]["error"]
    assert metrics.circuit_state.value(channel="slack") == 2
    assert metrics.circuit_transitions.value(channel="slack", to="open") == 1

    assert await w.deliver(anomaly()) is False  # sonraki uyarı hiç denenmeden DLQ'ya
    assert inner.calls == 2 and w.dlq.items[-1]["attempts"] == 1
    status = w.status()
    assert status["type"] == "Scripted" and status["circuit"]["state"] == "open"
    assert status["layers"][0] == "RetryingNotifier"


async def test_worker_reports_attempts_on_success() -> None:
    metrics = OmniLogMetrics()
    w = ChannelWorker("hook", Scripted(DOWN, None), POLICY, DeadLetterQueue(), metrics, sleep=Sleeps())
    assert await w.deliver(anomaly()) is True
    assert "circuit" not in w.status()
    assert metrics.alerts.value(channel="hook", status="sent") == 1


# --- Yapılandırma -----------------------------------------------------------------------------


def test_breaker_config_per_channel_override() -> None:
    base = CircuitBreakerConfig(failure_threshold=5, reset_seconds=60)
    assert base.for_channel(None) is base
    assert base.for_channel(False).enabled is False
    merged = base.for_channel({"failure_threshold": 2})
    assert (merged.failure_threshold, merged.reset_seconds) == (2, 60)
    with pytest.raises(ValueError):
        base.for_channel("yes")


@pytest.mark.parametrize(
    "override",
    ["circuit_breaker: { failure_threshold: 0 }", "circuit_breaker: yes", "circuit_breaker: { unknown: 1 }"],
)
def test_invalid_channel_breaker_is_config_error(override: str) -> None:
    text = f"alerts:\n  channels:\n    hook: {{ type: webhook, url: http://h.test, secret: ${{S}}, {override} }}\n"
    with pytest.raises(ConfigError, match="circuit_breaker"):
        load_config_text(text, env={"S": "x"})


def test_global_breaker_can_be_disabled() -> None:
    cfg = load_config_text("alerts:\n  circuit_breaker: { enabled: false }\n", env={})
    assert cfg.alerts.circuit_breaker.enabled is False
