"""AnomalyDetectionProcessor: dedektörleri çalıştırır ve ``anomaly.detected`` yayınlar.

Olayı değiştirmeden geçirir. Anomali örnekleri her zaman bir ``Masker``'dan geçirilir: zincir
sırası değiştirilip anomali adımı maskelemeden önceye alınsa bile örneklerde hassas veri sızmaz.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any, ClassVar

from omnilog.anomaly.base import DETECTORS
from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import AnomalyDetector, Processor
from omnilog.core.models import LogEvent
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.pipeline.base import BuildContext, register_processor
from omnilog.pipeline.masking import Masker, MaskOptions

# Yerleşik dedektörlerin kaydı için (yan etki).
from omnilog.anomaly import rate_spike, threshold  # noqa: F401  # isort: skip

logger = logging.getLogger("omnilog.anomaly")


class AnomalyDetectionProcessor(Processor):
    name: ClassVar[str] = "anomaly"

    def __init__(
        self,
        detectors: Sequence[AnomalyDetector],
        *,
        bus: EventBus,
        metrics: OmniLogMetrics,
        clock: Callable[[], float],
        sample_masker: Masker,
    ) -> None:
        self.detectors = list(detectors)
        self._bus = bus
        self._metrics = metrics
        self._clock = clock
        self._masker = sample_masker

    async def process(self, event: LogEvent) -> LogEvent | None:
        now = self._clock()
        for detector in self.detectors:
            try:
                anomalies = detector.observe(event, now)
            except Exception:
                self._metrics.processing_errors.inc(processor=f"detector:{detector.kind}")
                logger.exception("dedektör hata verdi", extra={"detector": detector.kind})
                continue
            for anomaly in anomalies:
                anomaly.samples = [self._masker.mask_value(s) for s in anomaly.samples]
                self._metrics.anomalies.inc(kind=anomaly.kind, severity=anomaly.severity.value)
                logger.warning("anomali tespit edildi", extra={"anomaly": anomaly.to_dict()})
                await self._bus.publish(Topics.ANOMALY_DETECTED, anomaly)
        return event


@register_processor("anomaly", "anomaly_detection")
def build_anomaly(options: Mapping[str, Any], ctx: BuildContext) -> Processor:
    detectors: list[AnomalyDetector] = []
    for i, spec in enumerate(options.get("detectors") or []):
        if not isinstance(spec, Mapping) or len(spec) != 1:
            raise ValueError(f"detectors[{i}] tam olarak bir anahtar içermeli")
        (name, opts), = spec.items()
        detectors.append(DETECTORS.get(name)(opts or {}))
    masker = ctx.shared.get("masker")
    if not isinstance(masker, Masker):
        masker = Masker(MaskOptions(mode="full"))
    return AnomalyDetectionProcessor(
        detectors, bus=ctx.bus, metrics=ctx.metrics, clock=ctx.clock, sample_masker=masker
    )
