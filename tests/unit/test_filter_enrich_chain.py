from __future__ import annotations

from typing import Any, ClassVar

import pytest

from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import Processor
from omnilog.core.models import LogEvent, LogLevel, PipelineError
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.pipeline import BuildContext, Pipeline, build_pipeline
from omnilog.pipeline.chain import REDACTED
from omnilog.pipeline.enrichment import EnrichmentProcessor, EnrichOptions, build_enrich
from omnilog.pipeline.filtering import build_filter
from omnilog.pipeline.geoip import StaticGeoIPProvider, load_geoip_provider
from tests.conftest import make_event


def ctx(metrics: OmniLogMetrics | None = None, rng_values: list[float] | None = None) -> BuildContext:
    values = iter(rng_values or [])
    return BuildContext(bus=EventBus(), metrics=metrics or OmniLogMetrics(), rng=lambda: next(values, 0.0))


# --- Filter -------------------------------------------------------------------------------------


async def test_filter_min_level_and_sampling() -> None:
    f = build_filter({"min_level": "INFO", "sample": {"DEBUG": 0.1}}, ctx(rng_values=[0.05, 0.5]))
    assert await f.process(make_event(level=LogLevel.TRACE)) is None
    kept = await f.process(make_event(level=LogLevel.DEBUG))
    assert kept is not None and "sampled" in kept.tags and kept.attributes["sample_rate"] == 0.1
    assert await f.process(make_event(level=LogLevel.DEBUG)) is None
    assert await f.process(make_event(level=LogLevel.ERROR)) is not None


async def test_filter_sources_and_regex() -> None:
    f = build_filter(
        {"sources_allow": ["payment-*", "auth"], "sources_deny": ["payment-test"], "include": ["order"], "exclude": ["healthcheck"]},
        ctx(),
    )
    assert await f.process(make_event("order ok", source="payment-api")) is not None
    assert await f.process(make_event("order ok", source="payment-test")) is None
    assert await f.process(make_event("order ok", source="billing")) is None
    assert await f.process(make_event("healthcheck order", source="auth")) is None
    assert await f.process(make_event("nothing", source="auth")) is None


def test_filter_invalid_options() -> None:
    with pytest.raises(ValueError):
        build_filter({"sample": {"DEBUG": 2}}, ctx())
    with pytest.raises(ValueError):
        build_filter({"sample": [1]}, ctx())
    with pytest.raises(ValueError):
        build_filter({"unknown": 1}, ctx())


# --- Enrichment ---------------------------------------------------------------------------------


async def test_enrichment_full() -> None:
    proc = build_enrich(
        {
            "environment": "prod",
            "service_map": {"legacy": "billing"},
            "geoip": {"provider": "static", "table": {"10.0.0.0/8": {"country": "internal"}, "10.1.0.0/16": {"country": "dc1"}}},
        },
        ctx(),
    )
    e = make_event(
        "payment failed traceparent 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        source="legacy",
        attributes={"hostname": "web-1", "client_ip": "10.1.2.3, 1.1.1.1"},
    )
    out = await proc.process(e)
    assert out is not None
    a = out.attributes
    assert a["host"] == "web-1" and a["environment"] == "prod" and a["service"] == "billing"
    assert a["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert a["geo"] == {"country": "dc1"}
    assert "env:prod" in out.tags and "collector_host" in a


async def test_enrichment_trace_from_attrs_and_kv_text() -> None:
    proc = EnrichmentProcessor(EnrichOptions(add_collector_host=False))
    e1 = await proc.process(make_event("x", attributes={"traceId": "abc12345", "app": "checkout"}))
    assert e1 is not None and e1.attributes["trace_id"] == "abc12345" and e1.attributes["service"] == "checkout"
    e2 = await proc.process(make_event("req done request_id=9f8e7d6c-1111 ok"))
    assert e2 is not None and e2.attributes["trace_id"] == "9f8e7d6c-1111"
    assert e2.attributes["service"] == "svc" and "collector_host" not in e2.attributes
    e3 = await proc.process(make_event("no trace here", attributes={"host": True}))
    assert e3 is not None and "trace_id" not in e3.attributes and "host" not in e3.attributes or e3.attributes["host"] is True


def test_geoip_static_and_loader() -> None:
    p = StaticGeoIPProvider({"192.168.0.0/16": {"c": "lan"}})
    assert p.lookup("192.168.1.1") == {"c": "lan"}
    assert p.lookup("8.8.8.8") is None and p.lookup("nope") is None and p.lookup("::1") is None
    custom = load_geoip_provider("tests.unit.test_filter_enrich_chain:FakeGeo", {})
    assert custom.lookup("1.2.3.4") == {"country": "TR"}
    with pytest.raises(ValueError):
        load_geoip_provider("no_colon_here", {})
    with pytest.raises(TypeError):
        load_geoip_provider("tests.unit.test_filter_enrich_chain:NOT_A_PROVIDER", {})


class FakeGeo:
    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options

    def lookup(self, ip: str) -> dict[str, Any] | None:
        return {"country": "TR"}


NOT_A_PROVIDER = 42


# --- Chain --------------------------------------------------------------------------------------


class Boom(Processor):
    name: ClassVar[str] = "boom"

    async def process(self, event: LogEvent) -> LogEvent | None:
        raise RuntimeError("kaboom")


class CriticalBoom(Boom):
    name: ClassVar[str] = "critical_boom"
    critical: ClassVar[bool] = True


class Tagger(Processor):
    name: ClassVar[str] = "tagger"

    def __init__(self) -> None:
        self.started = self.stopped = False

    async def process(self, event: LogEvent) -> LogEvent | None:
        event.tags.add("seen")
        return event

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True


async def test_fail_open_continues_with_processing_errors(metrics: OmniLogMetrics) -> None:
    bus = EventBus()
    errors: list[PipelineError] = []

    async def on_err(e: PipelineError) -> None:
        errors.append(e)

    bus.subscribe(Topics.PIPELINE_ERROR, on_err)
    tagger = Tagger()
    p = Pipeline([Boom(), tagger], bus=bus, metrics=metrics)
    await p.start()
    out = await p.run(make_event())
    await p.stop()
    assert out is not None and "seen" in out.tags
    assert out.processing_errors == ["boom: RuntimeError: kaboom"]
    assert errors[0].processor == "boom"
    assert metrics.processing_errors.value(processor="boom") == 1
    assert tagger.started and tagger.stopped


async def test_fail_closed_drops(metrics: OmniLogMetrics) -> None:
    p = Pipeline([Boom(), Tagger()], bus=EventBus(), metrics=metrics, failure_mode="fail_closed")
    assert await p.run(make_event()) is None
    assert metrics.events_dropped.value(reason="fail_closed") == 1


async def test_critical_failure_redacts_even_fail_open(metrics: OmniLogMetrics) -> None:
    p = Pipeline([CriticalBoom()], bus=EventBus(), metrics=metrics)
    out = await p.run(make_event("password=hunter2", attributes={"password": "hunter2"}))
    assert out is not None
    assert out.message == REDACTED and out.raw == REDACTED and "hunter2" not in str(out.to_dict())


async def test_build_pipeline_order_and_drop(metrics: OmniLogMetrics) -> None:
    c = ctx(metrics)
    p = build_pipeline([{"filter": {"min_level": "WARN"}}, {"mask": None}, {"enrich": {"environment": "staging"}}], c)
    assert [x.name for x in p.processors] == ["filter", "mask", "enrich"]
    assert await p.run(make_event(level=LogLevel.INFO)) is None
    assert metrics.events_dropped.value(reason="processor:filter") == 1
    reordered = build_pipeline([{"enrich": {}}, {"filter": {}}], c)
    assert [x.name for x in reordered.processors] == ["enrich", "filter"]


def test_build_pipeline_errors() -> None:
    with pytest.raises(ValueError, match="bir anahtar"):
        build_pipeline([{"a": {}, "b": {}}], ctx())
    with pytest.raises(KeyError):
        build_pipeline([{"nope": {}}], ctx())
    with pytest.raises(ValueError, match="kurulamadı"):
        build_pipeline([{"mask": {"rules": ["bogus"]}}], ctx())
