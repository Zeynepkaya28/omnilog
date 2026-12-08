"""ThresholdDetector: kayan pencerede (ör. 60 sn) anahtar başına seviye ≥ ``level`` olay sayısı eşiği.

Bellek: anahtar başına yalnızca son ``count`` zaman damgası tutulur (``deque(maxlen=count)``).
``count``'uncu olay ile en eskisi arasındaki süre pencereden kısaysa eşik aşılmıştır. Bir kez
tetiklendikten sonra koşul ortadan kalkana kadar yeniden tetiklenmez.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnilog.anomaly.base import GroupBy, KeyedState, SampleBuffer, group_key, register_detector, wall_window
from omnilog.core.interfaces import AnomalyDetector
from omnilog.core.models import AnomalyEvent, LogEvent, LogLevel, Severity


class ThresholdOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: LogLevel = LogLevel.ERROR
    count: int = Field(ge=1, le=1_000_000)
    window_seconds: float = Field(default=60.0, gt=0)
    severity: Severity = Severity.CRITICAL
    group_by: GroupBy = "source"
    max_keys: int = Field(default=10_000, ge=1)

    @field_validator("level", mode="before")
    @classmethod
    def _level(cls, v: object) -> LogLevel:
        return LogLevel.parse(v)


class _State:
    __slots__ = ("times", "fired", "samples")

    def __init__(self, count: int) -> None:
        self.times: deque[float] = deque(maxlen=count)
        self.fired = False
        self.samples = SampleBuffer()


class ThresholdDetector(AnomalyDetector):
    kind: ClassVar[str] = "error_threshold"

    def __init__(self, options: ThresholdOptions) -> None:
        self.options = options
        self.states: KeyedState[_State] = KeyedState(lambda: _State(options.count), options.max_keys)

    def observe(self, event: LogEvent, now: float) -> list[AnomalyEvent]:
        o = self.options
        if event.level < o.level:
            return []
        key = group_key(event, o.group_by)
        state = self.states.get(key)
        state.times.append(now)
        state.samples.add(event)
        exceeded = len(state.times) == o.count and now - state.times[0] <= o.window_seconds
        if not exceeded:
            state.fired = False
            return []
        if state.fired:
            return []
        state.fired = True
        start, end = wall_window(o.window_seconds)
        return [
            AnomalyEvent(
                kind=f"{o.level.name.lower()}_threshold",
                source=key,
                observed=float(len(state.times)),
                threshold=float(o.count),
                window_start=start,
                window_end=end,
                severity=o.severity,
                description=f"{o.window_seconds:g} sn içinde {o.count}+ {o.level.name} log",
                samples=state.samples.dump(),
            )
        ]


@register_detector("threshold")
def build_threshold(options: Mapping[str, Any]) -> AnomalyDetector:
    return ThresholdDetector(ThresholdOptions.model_validate(dict(options)))
