"""Son çare stratejisi: metni olduğu gibi mesaj yapar, seviyeyi anahtar kelimeden tahmin eder."""

from __future__ import annotations

import re

from omnilog.core.models import LogEvent
from omnilog.parsers.base import LogParser
from omnilog.parsers.registry import register_parser

_LEVEL_RE = re.compile(r"\b(FATAL|CRITICAL|ERROR|ERR|WARN(?:ING)?|INFO|DEBUG|TRACE)\b", re.IGNORECASE)


@register_parser("raw", "text", "plain")
class RawTextParser(LogParser):
    content_types = ("text/plain",)
    auto_detect = False

    def parse(self, raw: bytes | str) -> LogEvent:
        text = self.decode(raw).rstrip("\r\n")
        match = _LEVEL_RE.search(text[:200])
        return self.build_event(
            raw=text,
            timestamp=None,
            level=match.group(1) if match else "INFO",
            message=text,
            tags={"unstructured"},
        )
