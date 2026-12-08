"""JSON stratejisi. Yaygın alan adları (``@timestamp``, ``msg``, ``severity`` ...) normalize edilir;
geri kalan her alan ``attributes``'a gider. ``field_map`` seçeneğiyle özel eşleme yapılabilir."""

from __future__ import annotations

import json
from typing import Any

from omnilog.core.models import LogEvent
from omnilog.parsers.base import LogParser, ParseError
from omnilog.parsers.registry import register_parser

TIMESTAMP_KEYS = ("timestamp", "@timestamp", "time", "ts", "datetime", "date", "eventTime")
LEVEL_KEYS = ("level", "severity", "lvl", "loglevel", "log_level", "levelname")
MESSAGE_KEYS = ("message", "msg", "log", "text")


@register_parser("json", "ndjson", "jsonl")
class JsonParseStrategy(LogParser):
    content_types = ("application/json", "application/x-ndjson", "application/jsonl", "application/ld+json")

    def parse(self, raw: bytes | str) -> LogEvent:
        text = self.decode(raw).strip()
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise ParseError(f"geçersiz JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ParseError("JSON kaydı bir nesne olmalı")
        return self.from_mapping(data, text)

    def from_mapping(self, data: dict[str, Any], raw: str) -> LogEvent:
        attrs = dict(data)
        field_map: dict[str, str] = dict(self.options.get("field_map") or {})
        mapped: dict[str, Any] = {}
        for src_key, target in field_map.items():
            if src_key in attrs:
                mapped[target] = attrs.pop(src_key)
        timestamp = mapped.get("timestamp", _pop_first(attrs, TIMESTAMP_KEYS))
        level = mapped.get("level", _pop_first(attrs, LEVEL_KEYS))
        message = mapped.get("message", _pop_first(attrs, MESSAGE_KEYS))
        if message is not None and not isinstance(message, str):
            message = json.dumps(message, ensure_ascii=False, default=str)
        return self.build_event(raw=raw, timestamp=timestamp, level=level, message=message, attributes=attrs)

    @classmethod
    def sniff(cls, text: str) -> float:
        stripped = text.strip()
        if not (stripped.startswith("{") and stripped.endswith("}")):
            return 0.0
        try:
            return 1.0 if isinstance(json.loads(stripped), dict) else 0.0
        except (json.JSONDecodeError, RecursionError):
            return 0.1


def _pop_first(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in data:
            return data.pop(key)
    return None
