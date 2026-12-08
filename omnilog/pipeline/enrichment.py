"""EnrichmentProcessor: host, ortam, servis, GeoIP ve korelasyon kimliği (trace_id) ekler."""

from __future__ import annotations

import re
import socket
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from omnilog.core.interfaces import GeoIPProvider, Processor
from omnilog.core.models import LogEvent
from omnilog.pipeline.base import BuildContext, register_processor
from omnilog.pipeline.geoip import load_geoip_provider

HOST_KEYS = ("host", "hostname", "host_name", "server", "node")
SERVICE_KEYS = ("service", "service_name", "app", "app_name", "application", "logger_name")
TRACE_KEYS = ("trace_id", "traceId", "traceid", "correlation_id", "correlationId", "request_id", "x-request-id")
IP_KEYS = ("client_ip", "remote_addr", "ip", "src_ip", "source_ip", "x-forwarded-for")
_TRACE_RE = re.compile(
    r"(?:\b00-(?P<w3c>[0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}\b)|"
    r"(?:\b(?:trace[_-]?id|correlation[_-]?id|request[_-]?id|x-request-id)[\"']?\s*[:=]\s*[\"']?(?P<kv>[A-Za-z0-9-]{8,64}))",
    re.IGNORECASE,
)


class GeoIPOptions(BaseModel):
    model_config = ConfigDict(extra="allow")
    provider: str = "static"


class EnrichOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: str | None = None
    hostname: str | None = None
    service_map: dict[str, str] = Field(default_factory=dict)
    geoip: GeoIPOptions | None = None
    add_collector_host: bool = True


class EnrichmentProcessor(Processor):
    name: ClassVar[str] = "enrich"

    def __init__(self, options: EnrichOptions, geoip: GeoIPProvider | None = None) -> None:
        self.options = options
        self.geoip = geoip
        self._collector = socket.gethostname()

    async def process(self, event: LogEvent) -> LogEvent | None:
        attrs = event.attributes
        o = self.options
        host = o.hostname or _first(attrs, HOST_KEYS)
        if host:
            attrs["host"] = host
        if o.add_collector_host:
            attrs.setdefault("collector_host", self._collector)
        if o.environment:
            attrs["environment"] = o.environment
            event.tags.add(f"env:{o.environment}")
        service = o.service_map.get(event.source) or _first(attrs, SERVICE_KEYS) or event.source
        attrs["service"] = service
        trace = _first(attrs, TRACE_KEYS) or _trace_from_text(event.message)
        if trace:
            attrs["trace_id"] = trace
        if self.geoip is not None and "geo" not in attrs:
            ip = _first(attrs, IP_KEYS)
            if ip:
                geo = self.geoip.lookup(ip.split(",", 1)[0].strip())
                if geo:
                    attrs["geo"] = geo
        return event


def _first(attrs: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = attrs.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value):
            return str(value)
    return None


def _trace_from_text(text: str) -> str | None:
    match = _TRACE_RE.search(text)
    if not match:
        return None
    return match.group("w3c") or match.group("kv")


@register_processor("enrich", "enrichment")
def build_enrich(options: Mapping[str, Any], ctx: BuildContext) -> Processor:
    opts = EnrichOptions.model_validate(dict(options))
    geoip = None
    if opts.geoip is not None:
        geoip = load_geoip_provider(opts.geoip.provider, dict(opts.geoip.model_extra or {}))
    return EnrichmentProcessor(opts, geoip)
