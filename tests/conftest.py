from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from omnilog.core.models import LogEvent, LogLevel
from omnilog.observability.metrics import OmniLogMetrics


def make_event(
    message: str = "hello",
    *,
    level: LogLevel = LogLevel.INFO,
    source: str = "svc",
    attributes: dict[str, Any] | None = None,
    raw: str | None = None,
) -> LogEvent:
    return LogEvent(
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        source=source,
        level=level,
        message=message,
        raw=raw if raw is not None else message,
        attributes=attributes or {},
    )


@pytest.fixture
def metrics() -> OmniLogMetrics:
    return OmniLogMetrics()


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
