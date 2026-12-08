"""Zaman damgası ayrıştırma yardımcıları (her zaman UTC, timezone-aware döner)."""

from __future__ import annotations

from datetime import datetime, timezone


def parse_timestamp(value: object) -> datetime | None:
    """ISO-8601 metin, epoch saniye/milisaniye/mikrosaniye veya ``datetime`` → UTC ``datetime``.

    Tanınmazsa ``None`` döner; çağıran taraf ingest zamanını kullanır.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, (int, float)):
        return _from_epoch(float(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return _from_iso(text)
        return _from_epoch(number)
    return None


def _from_epoch(number: float) -> datetime | None:
    if number > 1e14:  # mikro saniye
        number /= 1e6
    elif number > 1e11:  # milisaniye
        number /= 1e3
    try:
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _from_iso(text: str) -> datetime | None:
    candidate = text.replace(",", ".", 1) if "," in text[:30] else text
    if " " in candidate and "T" not in candidate:
        candidate = candidate.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
