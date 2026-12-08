"""Örnek eklenti: Logfmt formatı (``level=info msg="hello world" user=42``).

Yalnızca bu dosya + yapılandırmada ``plugins: [examples.plugins.logfmt_parser]`` yeterlidir.
"""

from __future__ import annotations

import re
from typing import Any

from omnilog.core.models import LogEvent
from omnilog.parsers import LogParser, ParseError, register_parser

_PAIR_RE = re.compile(r'([\w.\-/]+)=("(?:[^"\\]|\\.)*"|\S*)')


@register_parser("logfmt")
class LogfmtParseStrategy(LogParser):
    content_types = ("text/logfmt",)

    def parse(self, raw: bytes | str) -> LogEvent:
        text = self.decode(raw).strip()
        pairs: dict[str, Any] = {}
        for key, value in _PAIR_RE.findall(text):
            if value.startswith('"'):
                value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            pairs[key] = value
        if not pairs:
            raise ParseError("logfmt anahtar=değer çifti bulunamadı")
        return self.build_event(
            raw=text,
            timestamp=pairs.pop("ts", pairs.pop("time", None)),
            level=pairs.pop("level", pairs.pop("lvl", None)),
            message=pairs.pop("msg", pairs.pop("message", None)),
            attributes=pairs,
        )

    @classmethod
    def sniff(cls, text: str) -> float:
        stripped = text.strip()
        if not stripped or stripped[0] in "{<[":
            return 0.0
        matches = _PAIR_RE.findall(stripped)
        return 0.6 if len(matches) >= 2 and ("level=" in stripped or "msg=" in stripped) else 0.0
