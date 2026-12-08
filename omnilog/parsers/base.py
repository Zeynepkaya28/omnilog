"""``LogParser`` — Strategy arayüzü.

Her format (JSON, CSV, Syslog, ...) bu arayüzün bir uygulamasıdır ve aynı ``LogEvent`` modelini
üretir. Ortak normalizasyon (zaman damgası, seviye, eksik alan etiketleri) ``build_event`` içinde
tek yerde yapılır; stratejiler yalnızca formatı alanlara ayırmaktan sorumludur.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import datetime
from typing import Any, ClassVar

from omnilog.core.models import LogEvent, LogLevel, utcnow
from omnilog.core.timeutil import parse_timestamp


class ParseError(Exception):
    """Kayıt bu formatta ayrıştırılamadı (factory bir sonraki seçeneğe geçer)."""


class SkipRecord(Exception):
    """Kayıt bir log değil (ör. CSV başlık satırı) ve sessizce atlanmalı."""


class LogParser(ABC):
    format_name: ClassVar[str] = ""
    #: Bu stratejinin otomatik eşleştiği Content-Type değerleri.
    content_types: ClassVar[tuple[str, ...]] = ()
    #: Otomatik algılamaya katılsın mı (RawTextParser katılmaz; son çaredir).
    auto_detect: ClassVar[bool] = True

    def __init__(self, source: str, options: Mapping[str, Any] | None = None) -> None:
        self.source = source
        self.options: Mapping[str, Any] = options or {}

    @abstractmethod
    def parse(self, raw: bytes | str) -> LogEvent:
        """Tek bir ham kaydı ayrıştırır. Başarısızsa ``ParseError`` fırlatır."""

    @classmethod
    def sniff(cls, text: str) -> float:
        """0–1 arası güven puanı: bu metin bu formatta mı? Otomatik algılamada kullanılır."""
        return 0.0

    @staticmethod
    def decode(raw: bytes | str) -> str:
        if isinstance(raw, bytes):
            text = raw.decode("utf-8", errors="replace")
        else:
            text = raw
        return text.lstrip("﻿")

    def build_event(
        self,
        *,
        raw: str,
        timestamp: object,
        level: object,
        message: object,
        attributes: dict[str, Any] | None = None,
        tags: set[str] | None = None,
    ) -> LogEvent:
        tag_set = set(tags or ())
        ts: datetime | None = parse_timestamp(timestamp)
        if ts is None:
            tag_set.add("timestamp_missing" if timestamp in (None, "") else "timestamp_invalid")
            ts = utcnow()
        if level in (None, ""):
            tag_set.add("level_missing")
        lvl = LogLevel.parse(level, default=LogLevel.INFO)
        if message is None:
            tag_set.add("message_missing")
            msg = ""
        else:
            msg = message if isinstance(message, str) else str(message)
        return LogEvent(
            timestamp=ts,
            source=self.source,
            level=lvl,
            message=msg,
            raw=raw,
            attributes=attributes or {},
            tags=tag_set,
        )
