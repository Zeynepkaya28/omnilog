"""Syslog stratejisi: RFC 5424 ve RFC 3164 (BSD).

Severity (PRI & 7) normalize edilir: 0–2 → FATAL, 3 → ERROR, 4 → WARN, 5–6 → INFO, 7 → DEBUG.
RFC 3164 yıl bilgisi taşımaz: içinde bulunulan yıl varsayılır, gelecekte kalırsa bir önceki yıl.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from omnilog.core.models import LogEvent, utcnow
from omnilog.parsers.base import LogParser, ParseError
from omnilog.parsers.registry import register_parser

_PRI_RE = re.compile(r"^<(\d{1,3})>")
_RFC3164_RE = re.compile(r"^([A-Z][a-z]{2})\s{1,2}(\d{1,2}) (\d{2}:\d{2}:\d{2}) (\S+) ?(.*)$", re.DOTALL)
_TAG_RE = re.compile(r"^([^:\[\s]{1,48})(?:\[([^\]]*)\])?:\s?(.*)$", re.DOTALL)
_MONTHS = {m: i for i, m in enumerate(("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec").split(), 1)}
FACILITIES = (
    "kern user mail daemon auth syslog lpr news uucp cron authpriv ftp ntp audit alert clock "
    "local0 local1 local2 local3 local4 local5 local6 local7"
).split()


@register_parser("syslog", "rfc5424", "rfc3164")
class SyslogParseStrategy(LogParser):
    content_types = ("application/syslog", "text/syslog")

    def __init__(self, *args: Any, now: datetime | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._fixed_now = now

    def parse(self, raw: bytes | str) -> LogEvent:
        text = self.decode(raw).rstrip("\r\n\x00")
        match = _PRI_RE.match(text)
        if not match:
            raise ParseError("syslog PRI alanı yok")
        pri = int(match.group(1))
        if pri > 191:
            raise ParseError(f"geçersiz PRI: {pri}")
        facility, severity = divmod(pri, 8)
        body = text[match.end() :]
        attrs: dict[str, Any] = {
            "syslog_facility": FACILITIES[facility],
            "syslog_severity": severity,
        }
        if body[:2] == "1 ":
            ts, message = self._parse_5424(body[2:], attrs)
        else:
            ts, message = self._parse_3164(body, attrs)
        return self.build_event(raw=text, timestamp=ts, level=severity, message=message, attributes=attrs)

    # --- RFC 5424 -------------------------------------------------------------------------------
    def _parse_5424(self, body: str, attrs: dict[str, Any]) -> tuple[object, str]:
        parts = body.split(" ", 5)
        if len(parts) < 6:
            raise ParseError("RFC 5424 başlığı eksik")
        ts_text, host, app, procid, msgid, rest = parts
        for key, value in (("host", host), ("app_name", app), ("procid", procid), ("msgid", msgid)):
            if value != "-":
                attrs[key] = value
        structured, message = _parse_structured_data(rest)
        if structured:
            attrs["structured_data"] = structured
        return (None if ts_text == "-" else ts_text), message.lstrip("﻿")

    # --- RFC 3164 -------------------------------------------------------------------------------
    def _parse_3164(self, body: str, attrs: dict[str, Any]) -> tuple[object, str]:
        match = _RFC3164_RE.match(body)
        if not match:
            raise ParseError("RFC 3164 başlığı tanınmadı")
        month_name, day, clock, host, content = match.groups()
        month = _MONTHS.get(month_name)
        if month is None:
            raise ParseError(f"geçersiz ay: {month_name}")
        now = self._fixed_now or utcnow()
        try:
            hh, mm, ss = (int(x) for x in clock.split(":"))
            ts = datetime(now.year, month, int(day), hh, mm, ss, tzinfo=timezone.utc)
            if ts > now + timedelta(days=1):
                ts = ts.replace(year=now.year - 1)
        except ValueError as exc:
            raise ParseError(f"geçersiz tarih: {exc}") from exc
        attrs["host"] = host
        tag = _TAG_RE.match(content)
        if tag:
            attrs["app_name"] = tag.group(1)
            if tag.group(2):
                attrs["procid"] = tag.group(2)
            content = tag.group(3)
        return ts, content

    @classmethod
    def sniff(cls, text: str) -> float:
        return 0.95 if _PRI_RE.match(text.lstrip()) else 0.0


def _parse_structured_data(rest: str) -> tuple[dict[str, dict[str, str]], str]:
    """``[id k="v" ...][id2 ...] MSG`` → ({id: {k: v}}, MSG). ``\\]``, ``\\"``, ``\\\\`` kaçışlarını destekler."""
    if rest.startswith("-"):
        return {}, rest[2:] if rest.startswith("- ") else rest[1:]
    result: dict[str, dict[str, str]] = {}
    i, n = 0, len(rest)
    while i < n and rest[i] == "[":
        end_id = i + 1
        while end_id < n and rest[end_id] not in " ]":
            end_id += 1
        sd_id = rest[i + 1 : end_id]
        params: dict[str, str] = {}
        i = end_id
        while i < n and rest[i] == " ":
            i += 1
            eq = rest.find("=", i)
            if eq == -1 or eq + 1 >= n or rest[eq + 1] != '"':
                raise ParseError("structured data parametresi bozuk")
            name = rest[i:eq]
            i = eq + 2
            value_chars: list[str] = []
            while i < n and rest[i] != '"':
                if rest[i] == "\\" and i + 1 < n and rest[i + 1] in '"\\]':
                    i += 1
                value_chars.append(rest[i])
                i += 1
            if i >= n:
                raise ParseError("structured data kapanmadı")
            params[name] = "".join(value_chars)
            i += 1
        if i >= n or rest[i] != "]":
            raise ParseError("structured data ']' ile kapanmadı")
        result[sd_id] = params
        i += 1
    if not result:
        raise ParseError("structured data bekleniyordu")
    message = rest[i + 1 :] if i < n and rest[i] == " " else rest[i:]
    return result, message
