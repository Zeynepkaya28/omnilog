"""RateSpikeDetector: son N pencerenin ortalamasına göre ani hacim artışı (z-score veya EWMA).

Her anahtar için sabit boyutlu pencere sayaçları tutulur (``history`` adet). İçinde bulunulan
pencerenin sayısı ``ortalama + sigma * std``'yi aştığı anda (pencere bitmeden) tetiklenir.
Std çok küçükse Poisson varsayımıyla ``sqrt(ortalama)`` (en az 1) taban olarak kullanılır;
böylece tamamen düz bir geçmişte tek bir fazla log alarm üretmez.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from omnilog.anomaly.base import GroupBy, KeyedState, SampleBuffer, group_key, register_detector, wall_window
from omnilog.core.interfaces import AnomalyDetector
from omnilog.core.models import AnomalyEvent, LogEvent, Severity


class RateSpikeOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sigma: float = Field(default=3.0, gt=0)
    window_seconds: float = Field(default=60.0, gt=0)
    history: int = Field(default=30, ge=2, le=10_000)
    min_history: int = Field(default=5, ge=2)
    min_count: int = Field(default=10, ge=1)
    method: Literal["zscore", "ewma"] = "zscore"
    alpha: float = Field(default=0.3, gt=0, le=1)
    severity: Severity = Severity.WARNING
    group_by: GroupBy = "source"
    max_keys: int = Field(default=10_000, ge=1)

    @model_validator(mode="after")
    def _history(self) -> RateSpikeOptions:
        if self.min_history > self.history:
            self.min_history = self.history
        return self


class _State:
    __slots__ = ("bucket_start", "count", "history", "fired", "ewma_mean", "ewma_var", "samples")

    def __init__(self, history: int) -> None:
        self.bucket_start: float | None = None
        self.count = 0
        self.history: deque[int] = deque(maxlen=history)
        self.fired = False
        self.ewma_mean: float | None = None
        self.ewma_var = 0.0
        self.samples = SampleBuffer()


class RateSpikeDetector(AnomalyDetector):
    kind: ClassVar[str] = "rate_spike"

    def __init__(self, options: RateSpikeOptions) -> None:
        self.options = options
        self.states: KeyedState[_State] = KeyedState(lambda: _State(options.history), options.max_keys)

    def observe(self, event: LogEvent, now: float) -> list[AnomalyEvent]:
        o = self.options
        key = group_key(event, o.group_by)
        st = self.states.get(key)
        self._roll(st, now)
        st.count += 1
        st.samples.add(event)
        if st.fired or st.count < o.min_count or len(st.history) < o.min_history:
            return []
        mean, std = self._baseline(st)
        limit = mean + o.sigma * max(std, math.sqrt(mean), 1.0)
        if st.count <= limit:
            return []
        st.fired = True
        start, end = wall_window(o.window_seconds)
        return [
            AnomalyEvent(
                kind=self.kind,
                source=key,
                observed=float(st.count),
                threshold=round(limit, 3),
                window_start=start,
                window_end=end,
                severity=o.severity,
                description=(
                    f"log hacmi {st.count}/{o.window_seconds:g}sn; beklenen ≈{mean:.1f} (σ={std:.1f}, {o.method})"
                ),
                samples=st.samples.dump(),
            )
        ]

    def _roll(self, st: _State, now: float) -> None:
        w = self.options.window_seconds
        if st.bucket_start is None:
            st.bucket_start = now
            return
        if now < st.bucket_start + w:
            return
        elapsed = int((now - st.bucket_start) // w)
        self._push(st, st.count)
        for _ in range(min(elapsed - 1, self.options.history)):
            self._push(st, 0)
        st.bucket_start += elapsed * w
        st.count = 0
        st.fired = False

    def _push(self, st: _State, value: int) -> None:
        st.history.append(value)
        a = self.options.alpha
        if st.ewma_mean is None:
            st.ewma_mean = float(value)
            return
        diff = value - st.ewma_mean
        st.ewma_mean += a * diff
        st.ewma_var = (1 - a) * (st.ewma_var + a * diff * diff)

    def _baseline(self, st: _State) -> tuple[float, float]:
        if self.options.method == "ewma" and st.ewma_mean is not None:
            return st.ewma_mean, math.sqrt(st.ewma_var)
        n = len(st.history)
        mean = sum(st.history) / n
        var = sum((x - mean) ** 2 for x in st.history) / n
        return mean, math.sqrt(var)


@register_detector("rate_spike", "ratespike")
def build_rate_spike(options: Mapping[str, Any]) -> AnomalyDetector:
    return RateSpikeDetector(RateSpikeOptions.model_validate(dict(options)))
