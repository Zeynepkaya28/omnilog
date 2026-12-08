"""FilterProcessor: seviye eşiği, kaynak beyaz/kara listesi (glob), regex dahil/hariç, örnekleme."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Callable, Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnilog.core.interfaces import Processor
from omnilog.core.models import LogEvent, LogLevel
from omnilog.pipeline.base import BuildContext, register_processor


class FilterOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_level: LogLevel | None = None
    sources_allow: list[str] | None = None
    sources_deny: list[str] = Field(default_factory=list)
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    sample: dict[LogLevel, float] = Field(default_factory=dict)

    @field_validator("min_level", mode="before")
    @classmethod
    def _level(cls, v: object) -> LogLevel | None:
        return None if v is None else LogLevel.parse(v)

    @field_validator("sample", mode="before")
    @classmethod
    def _sample(cls, v: object) -> dict[LogLevel, float]:
        if not isinstance(v, Mapping):
            raise ValueError("sample bir eşleme olmalı")
        out: dict[LogLevel, float] = {}
        for key, rate in v.items():
            r = float(rate)
            if not 0.0 <= r <= 1.0:
                raise ValueError(f"örnekleme oranı 0..1 olmalı: {key}={rate}")
            out[LogLevel.parse(key)] = r
        return out


class FilterProcessor(Processor):
    """``sample`` içinde adı geçen seviyeler ``min_level`` altında olsa bile o oranda tutulur."""

    name: ClassVar[str] = "filter"

    def __init__(self, options: FilterOptions, rng: Callable[[], float]) -> None:
        self.options = options
        self._rng = rng
        self._include = [re.compile(p) for p in options.include]
        self._exclude = [re.compile(p) for p in options.exclude]

    async def process(self, event: LogEvent) -> LogEvent | None:
        o = self.options
        if o.sources_deny and _matches(event.source, o.sources_deny):
            return None
        if o.sources_allow is not None and not _matches(event.source, o.sources_allow):
            return None
        rate = o.sample.get(event.level)
        if rate is None and o.min_level is not None and event.level < o.min_level:
            return None
        if self._exclude and any(p.search(event.message) for p in self._exclude):
            return None
        if self._include and not any(p.search(event.message) for p in self._include):
            return None
        if rate is not None:
            if self._rng() >= rate:
                return None
            event.tags.add("sampled")
            event.attributes["sample_rate"] = rate
        return event


def _matches(source: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(source, p) for p in patterns)


@register_processor("filter")
def build_filter(options: Mapping[str, Any], ctx: BuildContext) -> Processor:
    return FilterProcessor(FilterOptions.model_validate(dict(options)), ctx.rng)
