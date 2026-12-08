"""AlertManager: uyarı yorgunluğunu önleme ve önem derecesine göre yönlendirme.

``anomaly.detected``'a abone olur; (tür + kaynak) bazında cooldown uygular, rotaları çözer ve
``alert.routed`` yayınlar. Kanallar ``alert.routed``'a abone olan ``ChannelWorker``'lardır.

Cooldown içindeyken gelen aynı anahtarlı uyarılar sayılır ve bir sonraki gönderilen uyarıya
``suppressed_count`` olarak eklenir. Daha yüksek önemde bir anomali (WARNING → CRITICAL) cooldown'a
takılmaz.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from omnilog.config.schema import RouteConfig
from omnilog.core.bus import EventBus, Topics
from omnilog.core.models import AnomalyEvent, Severity
from omnilog.notifiers.delivery import RoutedAlert
from omnilog.observability.metrics import OmniLogMetrics

logger = logging.getLogger("omnilog.alerts")


@dataclass
class _CooldownEntry:
    sent_at: float
    severity: Severity
    suppressed: int = 0


class AlertManager:
    def __init__(
        self,
        bus: EventBus,
        routes: Sequence[RouteConfig],
        *,
        cooldown_seconds: float,
        clock: Callable[[], float],
        metrics: OmniLogMetrics,
        max_keys: int = 10_000,
    ) -> None:
        self._bus = bus
        self._routes = list(routes)
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._metrics = metrics
        self._max_keys = max_keys
        self._state: OrderedDict[tuple[str, str], _CooldownEntry] = OrderedDict()

    def attach(self) -> Callable[[], None]:
        return self._bus.subscribe(Topics.ANOMALY_DETECTED, self.handle)

    def channels_for(self, severity: Severity) -> tuple[str, ...]:
        out: list[str] = []
        for route in self._routes:
            if route.severity == "*" or route.severity == severity:
                out.extend(c for c in route.channels if c not in out)
        return tuple(out)

    async def handle(self, alert: AnomalyEvent) -> None:
        if not self._admit(alert):
            await self._bus.publish(Topics.ALERT_SUPPRESSED, alert)
            return
        channels = self.channels_for(alert.severity)
        if not channels:
            self._metrics.alerts_unrouted.inc(severity=alert.severity.value)
            logger.info("uyarı hiçbir rotayla eşleşmedi", extra={"severity": alert.severity.value, "kind": alert.kind})
        # Kanalsız yönlendirme de yayınlanır: panel "yönlendirilmedi" durumunu bu sayede gösterir.
        await self._bus.publish(Topics.ALERT_ROUTED, RoutedAlert(alert, channels))

    def _admit(self, alert: AnomalyEvent) -> bool:
        now = self._clock()
        key = alert.dedupe_key
        entry = self._state.get(key)
        if entry is not None and now - entry.sent_at < self._cooldown and alert.severity.rank <= entry.severity.rank:
            entry.suppressed += 1
            self._metrics.alerts_suppressed.inc(kind=alert.kind)
            return False
        alert.suppressed_count = entry.suppressed if entry is not None else 0
        self._state[key] = _CooldownEntry(sent_at=now, severity=alert.severity)
        self._state.move_to_end(key)
        if len(self._state) > self._max_keys:
            self._state.popitem(last=False)
        return True
