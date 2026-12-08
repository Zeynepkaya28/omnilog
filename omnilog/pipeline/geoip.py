"""GeoIP sağlayıcıları. ``GeoIPProvider`` protokolünü uygulayan her nesne takılabilir.

Yerleşik ``static`` sağlayıcı CIDR → konum tablosu kullanır (test/iç ağlar için). MaxMind gibi
harici bir sağlayıcı ``provider: "paket.modul:Sinif"`` ile yüklenir.
"""

from __future__ import annotations

import importlib
import ipaddress
from collections.abc import Callable, Mapping
from typing import Any

from omnilog.core.interfaces import GeoIPProvider
from omnilog.core.registry import Registry

GeoIPFactory = Callable[[Mapping[str, Any]], GeoIPProvider]
GEOIP_PROVIDERS: Registry[GeoIPFactory] = Registry("geoip provider")


class StaticGeoIPProvider:
    def __init__(self, table: Mapping[str, Mapping[str, Any]]) -> None:
        self._networks = sorted(
            ((ipaddress.ip_network(cidr, strict=False), dict(info)) for cidr, info in table.items()),
            key=lambda item: item[0].prefixlen,
            reverse=True,
        )

    def lookup(self, ip: str) -> dict[str, Any] | None:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return None
        for net, info in self._networks:
            if addr.version == net.version and addr in net:
                return dict(info)
        return None


def _static(options: Mapping[str, Any]) -> GeoIPProvider:
    return StaticGeoIPProvider(options.get("table", {}))


GEOIP_PROVIDERS.add("static", _static)


def load_geoip_provider(spec: str, options: Mapping[str, Any]) -> GeoIPProvider:
    if spec in GEOIP_PROVIDERS:
        return GEOIP_PROVIDERS.get(spec)(options)
    module_name, _, attr = spec.partition(":")
    if not attr:
        raise ValueError(f"GeoIP sağlayıcı 'modul:nesne' biçiminde olmalı: {spec}")
    target = getattr(importlib.import_module(module_name), attr)
    if isinstance(target, type) or (callable(target) and not isinstance(target, GeoIPProvider)):
        provider = target(options)
    else:
        provider = target
    if not isinstance(provider, GeoIPProvider):
        raise TypeError(f"{spec} GeoIPProvider arayüzünü uygulamıyor")
    return provider
