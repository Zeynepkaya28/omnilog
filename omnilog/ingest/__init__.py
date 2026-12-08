"""Veri toplama: HTTP, syslog (UDP/TCP), dosya takibi ve sınırlı ingest kuyruğu."""

from omnilog.ingest.service import IngestService, RawRecord

__all__ = ["IngestService", "RawRecord"]
