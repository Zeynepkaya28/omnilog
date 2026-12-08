from __future__ import annotations

import io
import json
import logging

import pytest

from omnilog.observability.logging import INTERNAL_MARKER, JsonFormatter, setup_logging
from omnilog.observability.metrics import MetricsRegistry, OmniLogMetrics


def test_metrics_render_prometheus_format() -> None:
    m = OmniLogMetrics()
    m.events_received.inc(source='a"b')
    m.events_received.inc(2, source="x")
    m.queue_depth.set_function(lambda: 7)
    m.processing_seconds.observe(0.5)
    m.processing_seconds.observe(0.25)
    m.alerts.inc(0.5, channel="c")
    text = m.render()
    assert '# TYPE omnilog_events_received_total counter' in text
    assert 'omnilog_events_received_total{source="a\\"b"} 1' in text
    assert 'omnilog_events_received_total{source="x"} 2' in text
    assert "omnilog_ingest_queue_depth 7" in text
    assert "omnilog_processing_seconds_sum 0.75" in text and "omnilog_processing_seconds_count 2" in text
    assert 'omnilog_alerts_total{channel="c"} 0.5' in text
    assert m.queue_depth.value() == 7 and m.events_received.value(source="x") == 2
    m.queue_capacity.set(5)
    assert m.queue_capacity.value() == 5


def test_registry_reuse_and_type_conflict() -> None:
    r = MetricsRegistry()
    c = r.counter("x", "h")
    assert r.counter("x", "h") is c
    with pytest.raises(TypeError):
        r.gauge("x", "h")


def test_json_formatter_marks_internal_logs() -> None:
    stream = io.StringIO()
    setup_logging("DEBUG", stream)
    log = logging.getLogger("omnilog.test")
    log.info("merhaba", extra={"channel": "slack"})
    try:
        raise ValueError("x")
    except ValueError:
        log.exception("hata")
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert lines[0]["message"] == "merhaba" and lines[0][INTERNAL_MARKER] is True
    assert lines[0]["channel"] == "slack" and lines[0]["logger"] == "omnilog.test"
    assert "ValueError" in lines[1]["exception"]
    record = logging.LogRecord("n", logging.INFO, "p", 1, "m", None, None)
    assert json.loads(JsonFormatter().format(record))["level"] == "INFO"
    setup_logging("WARNING")
