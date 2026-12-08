from __future__ import annotations

import pytest

from omnilog.anomaly import DETECTORS, KeyedState, RateSpikeDetector, ThresholdDetector
from omnilog.anomaly.rate_spike import RateSpikeOptions
from omnilog.anomaly.threshold import ThresholdOptions
from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import AnomalyDetector
from omnilog.core.models import AnomalyEvent, LogEvent, LogLevel, Severity
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.pipeline import BuildContext, build_pipeline
from tests.conftest import FakeClock, make_event


def err(source: str = "payment-api", msg: str = "boom", **attrs: object) -> LogEvent:
    return make_event(msg, level=LogLevel.ERROR, source=source, attributes=dict(attrs))


def test_threshold_fires_once_per_burst_and_rearms() -> None:
    d = ThresholdDetector(ThresholdOptions(count=3, window_seconds=60))
    assert d.observe(make_event(level=LogLevel.WARN), 0) == []
    assert d.observe(err(), 1) == [] and d.observe(err(), 2) == []
    fired = d.observe(err(msg="third"), 3)
    assert len(fired) == 1
    a = fired[0]
    assert a.kind == "error_threshold" and a.source == "payment-api" and a.observed == 3 and a.threshold == 3
    assert a.severity is Severity.CRITICAL and len(a.samples) == 3 and a.samples[-1]["message"] == "third"
    assert d.observe(err(), 4) == []  # hâlâ tetikli
    assert d.observe(err(), 200) == []  # pencere dışı → yeniden kurulur
    assert d.observe(err(), 201) == []
    assert len(d.observe(err(), 202)) == 1


def test_threshold_slow_errors_do_not_fire_and_sources_isolated() -> None:
    d = ThresholdDetector(ThresholdOptions(count=3, window_seconds=10))
    for t in range(0, 100, 6):
        assert d.observe(err(), t) == []
    assert d.observe(err("a"), 0) == [] and d.observe(err("b"), 0) == [] and d.observe(err("a"), 1) == []


def test_threshold_group_by_service_and_samples_capped() -> None:
    d = ThresholdDetector(ThresholdOptions(count=8, window_seconds=60, group_by="service", level="WARN"))  # type: ignore[arg-type]
    out: list[AnomalyEvent] = []
    for i in range(8):
        out += d.observe(err(source=f"pod-{i}", service="checkout"), i)
    assert len(out) == 1 and out[0].source == "checkout" and len(out[0].samples) == 5


def test_keyed_state_is_memory_bounded() -> None:
    st: KeyedState[list[int]] = KeyedState(list, max_keys=3)
    for k in "abcd":
        st.get(k)
    assert len(st) == 3 and "a" not in st and "d" in st
    st.get("b")
    st.get("e")
    assert "b" in st and "c" not in st
    d = ThresholdDetector(ThresholdOptions(count=2, max_keys=5))
    for i in range(100):
        d.observe(err(f"s{i}"), i)
    assert len(d.states) == 5


def feed(d: RateSpikeDetector, clock: FakeClock, per_window: list[int], source: str = "api") -> list[AnomalyEvent]:
    out: list[AnomalyEvent] = []
    for n in per_window:
        for _ in range(n):
            out += d.observe(make_event(source=source), clock())
        clock.advance(60)
    return out


def test_rate_spike_detects_3_sigma_burst(clock: FakeClock) -> None:
    d = RateSpikeDetector(RateSpikeOptions(sigma=3, window_seconds=60, history=30, min_history=5))
    baseline = [20, 22, 19, 21, 20, 18, 22, 20]
    assert feed(d, clock, baseline) == []
    spikes = feed(d, clock, [200])
    assert len(spikes) == 1  # pencere başına bir kez
    s = spikes[0]
    assert s.kind == "rate_spike" and s.severity is Severity.WARNING and s.observed > s.threshold
    assert feed(d, clock, [21, 20]) == []


def test_rate_spike_needs_history_and_min_count(clock: FakeClock) -> None:
    d = RateSpikeDetector(RateSpikeOptions(min_history=5, min_count=10))
    assert feed(d, clock, [1, 1, 500]) == []  # yeterli geçmiş yok
    d2 = RateSpikeDetector(RateSpikeOptions(min_history=3, min_count=10))
    assert feed(d2, clock, [0, 0, 0, 0, 9]) == []  # min_count altında


def test_rate_spike_gap_fills_zero_windows(clock: FakeClock) -> None:
    d = RateSpikeDetector(RateSpikeOptions(history=5, min_history=2))
    feed(d, clock, [5])
    clock.advance(60 * 10)
    d.observe(make_event(source="api"), clock())
    st = d.states.get("api")
    assert list(st.history)[-1] == 0 and len(st.history) <= 5


def test_rate_spike_ewma(clock: FakeClock) -> None:
    d = RateSpikeDetector(RateSpikeOptions(method="ewma", alpha=0.5, min_history=4))
    assert feed(d, clock, [30, 31, 29, 30, 30]) == []
    assert len(feed(d, clock, [300])) == 1


def test_rate_spike_options_clamp() -> None:
    assert RateSpikeOptions(history=3, min_history=10).min_history == 3


def test_detector_registry() -> None:
    assert {"threshold", "rate_spike"} <= set(DETECTORS.names())
    with pytest.raises(ValueError):
        DETECTORS.get("threshold")({"count": 0})


class Crashy(AnomalyDetector):
    kind = "crashy"

    def observe(self, event: LogEvent, now: float) -> list[AnomalyEvent]:
        raise RuntimeError("x")


async def test_anomaly_step_publishes_masked_samples(clock: FakeClock) -> None:
    bus = EventBus()
    seen: list[AnomalyEvent] = []

    async def on_anomaly(a: AnomalyEvent) -> None:
        seen.append(a)

    bus.subscribe(Topics.ANOMALY_DETECTED, on_anomaly)
    metrics = OmniLogMetrics()
    ctx = BuildContext(bus=bus, metrics=metrics, clock=clock)
    # Anomali adımı maskelemeden ÖNCE: örnekler yine de maskelenmeli.
    p = build_pipeline([{"anomaly": {"detectors": [{"threshold": {"count": 2, "window_seconds": 60}}]}}, {"mask": {}}], ctx)
    step = p.processors[0]
    step.detectors.insert(0, Crashy())  # type: ignore[attr-defined]
    await p.run(err(msg="card 4111111111111111 password=hunter2"))
    out = await p.run(err(msg="card 4111111111111111 password=hunter2"))
    assert out is not None and "4111111111111111" not in out.message
    assert len(seen) == 1
    assert "4111111111111111" not in str(seen[0].samples) and "hunter2" not in str(seen[0].samples)
    assert metrics.anomalies.value(kind="error_threshold", severity="CRITICAL") == 1
    assert metrics.processing_errors.value(processor="detector:crashy") == 2


def test_anomaly_step_bad_spec() -> None:
    ctx = BuildContext(bus=EventBus(), metrics=OmniLogMetrics())
    with pytest.raises(ValueError):
        build_pipeline([{"anomaly": {"detectors": [{"a": {}, "b": {}}]}}], ctx)
