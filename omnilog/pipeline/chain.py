"""Pipeline — Chain of Responsibility.

Her halka olayı işler, değiştirir ya da ``None`` ile zinciri keser. Klasik CoR'dan farkı: halkalar
birbirini değil, ``Pipeline`` sırayı bilir; sıra tamamen YAML'dan gelir ve halkalar birbirinden
bağımsız test edilebilir.

Hata politikası:
* ``fail_open`` (varsayılan): hata loglanır, ``processing_errors``'a eklenir, olay sonraki adıma geçer.
* ``fail_closed``: hata veren olay düşürülür.
* ``critical`` işlemci (maskeleme) hata verirse olayın metin alanları her iki modda da karartılır.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import Processor
from omnilog.core.models import LogEvent, PipelineError
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.pipeline.base import PROCESSORS, BuildContext

# Yerleşik işlemcilerin kaydı için (yan etki).
from omnilog.pipeline import anomaly_step, enrichment, filtering, masking  # noqa: F401  # isort: skip

logger = logging.getLogger("omnilog.pipeline")

FailureMode = Literal["fail_open", "fail_closed"]
REDACTED = "[REDACTED: maskeleme başarısız]"


class Pipeline:
    def __init__(
        self,
        processors: Sequence[Processor],
        *,
        bus: EventBus,
        metrics: OmniLogMetrics,
        failure_mode: FailureMode = "fail_open",
    ) -> None:
        self.processors = list(processors)
        self._bus = bus
        self._metrics = metrics
        self.failure_mode = failure_mode

    async def start(self) -> None:
        for p in self.processors:
            await p.start()

    async def stop(self) -> None:
        for p in reversed(self.processors):
            await p.stop()

    async def run(self, event: LogEvent) -> LogEvent | None:
        for processor in self.processors:
            try:
                result = await processor.process(event)
            except Exception as exc:
                if not await self._handle_error(processor, event, exc):
                    return None
                continue
            if result is None:
                self._metrics.events_dropped.inc(reason=f"processor:{processor.name}")
                return None
            event = result
        return event

    async def _handle_error(self, processor: Processor, event: LogEvent, exc: Exception) -> bool:
        """Hata kaydını yapar; olay devam edecekse ``True`` döner."""
        error = f"{processor.name}: {type(exc).__name__}: {exc}"
        event.processing_errors.append(error)
        self._metrics.processing_errors.inc(processor=processor.name)
        logger.error(
            "işlemci hata verdi",
            exc_info=exc,
            extra={"processor": processor.name, "event_id": str(event.id), "source": event.source},
        )
        if processor.critical:
            redact(event)
        await self._bus.publish(
            Topics.PIPELINE_ERROR,
            PipelineError(processor=processor.name, event_id=event.id, source=event.source, error=error),
        )
        if self.failure_mode == "fail_closed":
            self._metrics.events_dropped.inc(reason="fail_closed")
            return False
        return True


def redact(event: LogEvent) -> None:
    event.message = REDACTED
    event.raw = REDACTED
    event.attributes = {"redacted": True}
    event.tags.add("redacted")


def build_pipeline(
    steps: Sequence[Mapping[str, Any]],
    ctx: BuildContext,
    failure_mode: FailureMode = "fail_open",
) -> Pipeline:
    processors: list[Processor] = []
    for i, step in enumerate(steps):
        if len(step) != 1:
            raise ValueError(f"pipeline[{i}] tam olarak bir anahtar içermeli")
        (name, options), = step.items()
        factory = PROCESSORS.get(name)
        try:
            processors.append(factory(options or {}, ctx))
        except Exception as exc:
            raise ValueError(f"pipeline[{i}] ({name}) kurulamadı: {exc}") from exc
    return Pipeline(processors, bus=ctx.bus, metrics=ctx.metrics, failure_mode=failure_mode)
