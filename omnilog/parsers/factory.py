"""``ParserFactory`` — Factory Method deseni.

``create_parser`` hangi somut stratejinin üretileceğine çalışma zamanında karar verir. Somut
sınıfları bilmez; ``PARSERS`` kaydından isimle alır. Bu yüzden yeni format eklemek factory'yi
değiştirmeyi gerektirmez.

Çözümleme sırası: kaynak yapılandırması → Content-Type → transport (syslog portu) →
otomatik algılama (``sniff``) → ``RawTextParser``. ``parse`` asla istisna fırlatmaz.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any

from omnilog.config.schema import SourceConfig
from omnilog.core.models import LogEvent
from omnilog.core.registry import Registry
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.parsers.base import LogParser, ParseError, SkipRecord
from omnilog.parsers.registry import PARSERS

# Yerleşik stratejilerin kaydolması için import (yan etki).
from omnilog.parsers import csv_parser, json_parser, raw_parser, syslog_parser  # noqa: F401  # isort: skip

logger = logging.getLogger("omnilog.parsers")

FALLBACK_FORMAT = "raw"
TRANSPORT_FORMATS = {"syslog": "syslog"}


class ParserFactory:
    def __init__(
        self,
        sources: Sequence[SourceConfig] = (),
        *,
        registry: Registry[type[LogParser]] = PARSERS,
        metrics: OmniLogMetrics | None = None,
        cache_size: int = 4096,
    ) -> None:
        self._registry = registry
        self._sources = {s.id: s for s in sources}
        for src in sources:
            if src.format is not None:
                registry.get(src.format)  # bilinmeyen formatı açılışta yakala
        self._metrics = metrics
        self._cache: OrderedDict[tuple[str, str], LogParser] = OrderedDict()
        self._cache_size = cache_size

    # --- Factory Method --------------------------------------------------------------------------
    def create_parser(self, source_id: str, format_name: str) -> LogParser:
        fmt = self._registry.canonical(format_name)
        key = (source_id, fmt)
        parser = self._cache.get(key)
        if parser is not None:
            self._cache.move_to_end(key)
            return parser
        options: Mapping[str, Any] = {}
        src = self._sources.get(source_id)
        if src is not None and (src.format is None or self._registry.canonical(src.format) == fmt):
            options = src.parser_options
        parser = self._registry.get(fmt)(source_id, options)
        self._cache[key] = parser
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return parser

    def resolve_format(
        self, source_id: str, content_type: str | None = None, transport: str | None = None
    ) -> str | None:
        src = self._sources.get(source_id)
        if src is not None and src.format:
            return src.format
        if content_type:
            ctype = content_type.split(";", 1)[0].strip().lower()
            for name, cls in self._registry:
                if ctype in cls.content_types and cls.auto_detect:
                    return name
        if transport:
            return TRANSPORT_FORMATS.get(transport)
        return None

    def detect_format(self, text: str, exclude: str | None = None) -> str | None:
        best_name, best_score = None, 0.0
        sample = text[:4096]
        for name, cls in self._registry:
            if not cls.auto_detect or name == exclude:
                continue
            try:
                score = cls.sniff(sample)
            except Exception:  # bir eklentinin sniff hatası sistemi çökertmemeli
                logger.exception("sniff hatası", extra={"parser": name})
                continue
            if score > best_score:
                best_name, best_score = name, score
        return best_name if best_score >= 0.3 else None

    def parse(
        self,
        source_id: str,
        raw: bytes | str,
        *,
        content_type: str | None = None,
        transport: str | None = None,
    ) -> LogEvent | None:
        """Ayrıştırır; ``None`` yalnızca atlanacak kayıtlarda (CSV başlığı) döner. Asla fırlatmaz."""
        text = LogParser.decode(raw)
        tried: str | None = self.resolve_format(source_id, content_type, transport)
        errors: list[str] = []
        if tried is not None:
            try:
                return self.create_parser(source_id, tried).parse(text)
            except SkipRecord:
                return None
            except Exception as exc:
                errors.append(f"{tried}: {exc}")
        detected = self.detect_format(text, exclude=self._registry.canonical(tried) if tried else None)
        if detected is not None:
            try:
                event = self.create_parser(source_id, detected).parse(text)
                if tried is not None:
                    event.tags.add("format_mismatch")
                return event
            except SkipRecord:
                return None
            except Exception as exc:
                errors.append(f"{detected}: {exc}")
        return self._fallback(source_id, text, errors)

    def _fallback(self, source_id: str, text: str, errors: list[str]) -> LogEvent:
        try:
            event = self.create_parser(source_id, FALLBACK_FORMAT).parse(text)
        except Exception as exc:  # pragma: no cover - RawTextParser pratikte başarısız olmaz
            errors.append(f"raw: {exc}")
            from omnilog.core.models import LogLevel, utcnow

            event = LogEvent(timestamp=utcnow(), source=source_id, level=LogLevel.INFO, message=text, raw=text)
        event.parse_error = True
        if errors:
            event.attributes["parse_error_reason"] = "; ".join(errors)[:500]
        if self._metrics is not None:
            self._metrics.parse_errors.inc(source=source_id)
        return event
