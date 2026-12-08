from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from omnilog.core.models import AnomalyEvent, LogEvent, LogLevel, Severity
from omnilog.core.timeutil import parse_timestamp


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("warning", LogLevel.WARN),
        ("WARN", LogLevel.WARN),
        (4, LogLevel.WARN),
        ("4", LogLevel.WARN),
        ("err", LogLevel.ERROR),
        ("CRITICAL", LogLevel.FATAL),
        (0, LogLevel.FATAL),
        (7, LogLevel.DEBUG),
        (6, LogLevel.INFO),
        ("notice", LogLevel.INFO),
        (40, LogLevel.ERROR),
        (50, LogLevel.FATAL),
        (30, LogLevel.WARN),
        (20, LogLevel.INFO),
        (10, LogLevel.DEBUG),
        (8, LogLevel.TRACE),
        (" Trace ", LogLevel.TRACE),
        (LogLevel.ERROR, LogLevel.ERROR),
        (3.0, LogLevel.ERROR),
    ],
)
def test_level_normalization(value: object, expected: LogLevel) -> None:
    assert LogLevel.parse(value) is expected


def test_level_unknown_uses_default_or_raises() -> None:
    assert LogLevel.parse("bogus", default=LogLevel.INFO) is LogLevel.INFO
    assert LogLevel.parse(None, default=LogLevel.DEBUG) is LogLevel.DEBUG
    with pytest.raises(ValueError):
        LogLevel.parse("bogus")
    with pytest.raises(ValueError):
        LogLevel.parse(True)


def test_severity_rank_order() -> None:
    assert Severity.INFO.rank < Severity.WARNING.rank < Severity.CRITICAL.rank


def test_log_event_forces_utc() -> None:
    naive = LogEvent(timestamp=datetime(2026, 1, 1, 12), source="s", level=LogLevel.INFO, message="m", raw="m")
    assert naive.timestamp.tzinfo is timezone.utc
    plus3 = timezone(timedelta(hours=3))
    aware = LogEvent(
        timestamp=datetime(2026, 1, 1, 15, tzinfo=plus3), source="s", level=LogLevel.INFO, message="m", raw="m"
    )
    assert aware.timestamp == datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    assert aware.timestamp.utcoffset() == timedelta(0)
    d = aware.to_dict()
    assert d["level"] == "INFO" and d["source"] == "s" and d["parse_error"] is False


def test_anomaly_event_caps_samples_and_serializes() -> None:
    now = datetime.now(timezone.utc)
    a = AnomalyEvent(
        kind="k", source="s", observed=10, threshold=5, window_start=now, window_end=now,
        severity=Severity.CRITICAL, samples=[{"i": i} for i in range(9)],
    )
    assert len(a.samples) == 5 and a.samples[-1] == {"i": 8}
    assert a.dedupe_key == ("k", "s")
    assert a.to_dict()["severity"] == "CRITICAL"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-03-01T10:00:00Z", datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
        ("2026-03-01 13:00:00+03:00", datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
        ("2026-03-01T10:00:00,500", datetime(2026, 3, 1, 10, 0, 0, 500000, tzinfo=timezone.utc)),
        (1772359200, datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
        (1772359200000, datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
        (1772359200000000, datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
        ("1772359200", datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
        (datetime(2026, 3, 1, 10), datetime(2026, 3, 1, 10, tzinfo=timezone.utc)),
    ],
)
def test_parse_timestamp(value: object, expected: datetime) -> None:
    assert parse_timestamp(value) == expected


@pytest.mark.parametrize("value", [None, "", "not a date", True, [], 1e30, "  "])
def test_parse_timestamp_invalid(value: object) -> None:
    assert parse_timestamp(value) is None
