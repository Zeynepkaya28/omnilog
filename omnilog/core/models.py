"""Ortak veri modelleri.

Tüm parser stratejileri aynı ``LogEvent`` modelini üretir; böylece pipeline, dedektörler ve
notifier'lar logun hangi formatta geldiğini bilmek zorunda kalmaz.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


class LogLevel(enum.IntEnum):
    """Normalize edilmiş log seviyesi. ``IntEnum`` olduğu için eşik karşılaştırması doğrudan yapılır."""

    TRACE = 5
    DEBUG = 10
    INFO = 20
    WARN = 30
    ERROR = 40
    FATAL = 50

    @classmethod
    def parse(cls, value: object, default: LogLevel | None = None) -> LogLevel:
        """Farklı yazımları tek seviyeye indirger.

        ``"warning"``, ``"WARN"`` ve syslog severity ``4`` → ``WARN``. 0–7 arası tamsayılar syslog
        severity, 10/20/30/40/50 Python logging seviyesi olarak yorumlanır.
        """
        if isinstance(value, LogLevel):
            return value
        if isinstance(value, bool) or value is None:
            return cls._fallback(value, default)
        if isinstance(value, (int, float)):
            return cls._from_number(int(value))
        if isinstance(value, str):
            key = value.strip().lower()
            if key.isdigit():
                return cls._from_number(int(key))
            found = _ALIASES.get(key)
            if found is not None:
                return found
        return cls._fallback(value, default)

    @classmethod
    def _from_number(cls, number: int) -> LogLevel:
        if 0 <= number <= 7:
            return _SYSLOG_SEVERITY[number]
        if number >= 50:
            return cls.FATAL
        if number >= 40:
            return cls.ERROR
        if number >= 30:
            return cls.WARN
        if number >= 20:
            return cls.INFO
        if number >= 10:
            return cls.DEBUG
        return cls.TRACE

    @classmethod
    def _fallback(cls, value: object, default: LogLevel | None) -> LogLevel:
        if default is not None:
            return default
        raise ValueError(f"tanınmayan log seviyesi: {value!r}")


_ALIASES: dict[str, LogLevel] = {
    "trace": LogLevel.TRACE,
    "verbose": LogLevel.TRACE,
    "finest": LogLevel.TRACE,
    "debug": LogLevel.DEBUG,
    "dbg": LogLevel.DEBUG,
    "fine": LogLevel.DEBUG,
    "info": LogLevel.INFO,
    "information": LogLevel.INFO,
    "informational": LogLevel.INFO,
    "notice": LogLevel.INFO,
    "warn": LogLevel.WARN,
    "warning": LogLevel.WARN,
    "error": LogLevel.ERROR,
    "err": LogLevel.ERROR,
    "severe": LogLevel.ERROR,
    "fatal": LogLevel.FATAL,
    "critical": LogLevel.FATAL,
    "crit": LogLevel.FATAL,
    "alert": LogLevel.FATAL,
    "emerg": LogLevel.FATAL,
    "emergency": LogLevel.FATAL,
    "panic": LogLevel.FATAL,
}

# RFC 5424 severity: 0 emerg, 1 alert, 2 crit, 3 err, 4 warning, 5 notice, 6 info, 7 debug
_SYSLOG_SEVERITY: dict[int, LogLevel] = {
    0: LogLevel.FATAL,
    1: LogLevel.FATAL,
    2: LogLevel.FATAL,
    3: LogLevel.ERROR,
    4: LogLevel.WARN,
    5: LogLevel.INFO,
    6: LogLevel.INFO,
    7: LogLevel.DEBUG,
}


class Severity(str, enum.Enum):
    """Uyarı önem derecesi (yönlendirme ve cooldown yükseltmesi için sıralanabilir)."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {Severity.INFO: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class LogEvent:
    """Formattan bağımsız, normalize edilmiş log olayı."""

    timestamp: datetime
    source: str
    level: LogLevel
    message: str
    raw: str
    attributes: dict[str, Any] = field(default_factory=dict)
    tags: set[str] = field(default_factory=set)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    parse_error: bool = False
    processing_errors: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            self.timestamp = self.timestamp.replace(tzinfo=timezone.utc)
        else:
            self.timestamp = self.timestamp.astimezone(timezone.utc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "timestamp": self.timestamp.isoformat(),
            "source": self.source,
            "level": self.level.name,
            "message": self.message,
            "attributes": self.attributes,
            "tags": sorted(self.tags),
            "raw": self.raw,
            "parse_error": self.parse_error,
            "processing_errors": list(self.processing_errors),
        }


@dataclass(slots=True)
class AnomalyEvent:
    """Bir dedektörün ürettiği anomali. ``samples`` en fazla 5 maskelenmiş log içerir."""

    kind: str
    source: str
    observed: float
    threshold: float
    window_start: datetime
    window_end: datetime
    severity: Severity
    description: str = ""
    samples: list[dict[str, Any]] = field(default_factory=list)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    detected_at: datetime = field(default_factory=utcnow)
    suppressed_count: int = 0

    MAX_SAMPLES = 5

    def __post_init__(self) -> None:
        if len(self.samples) > self.MAX_SAMPLES:
            self.samples = self.samples[-self.MAX_SAMPLES :]

    @property
    def dedupe_key(self) -> tuple[str, str]:
        return (self.kind, self.source)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "kind": self.kind,
            "source": self.source,
            "severity": self.severity.value,
            "observed": self.observed,
            "threshold": self.threshold,
            "window_start": self.window_start.isoformat(),
            "window_end": self.window_end.isoformat(),
            "detected_at": self.detected_at.isoformat(),
            "description": self.description,
            "samples": self.samples,
            "suppressed_count": self.suppressed_count,
        }


@dataclass(slots=True, frozen=True)
class PipelineError:
    """``pipeline.error`` konusunda yayınlanan hata kaydı."""

    processor: str
    event_id: uuid.UUID
    source: str
    error: str
