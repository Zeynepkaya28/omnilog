"""İşlemci kaydı ve kurulum bağlamı.

Her işlemci ``@register_processor("ad")`` ile kaydolur ve ``from_config(options, ctx)`` ile kurulur.
Zincir kurucu yalnızca kayda bakar; yeni bir işlemci çekirdeğe dokunmadan eklenir.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from omnilog.core.bus import EventBus
from omnilog.core.interfaces import Processor
from omnilog.core.registry import Registry
from omnilog.observability.metrics import OmniLogMetrics


@dataclass
class BuildContext:
    bus: EventBus
    metrics: OmniLogMetrics
    clock: Callable[[], float] = time.monotonic
    rng: Callable[[], float] = random.random
    #: Önceki adımların kaydettiği paylaşılan nesneler (ör. ``masker``).
    shared: dict[str, Any] = field(default_factory=dict)


class ProcessorFactory(Protocol):
    def __call__(self, options: Mapping[str, Any], ctx: BuildContext) -> Processor: ...


PROCESSORS: Registry[ProcessorFactory] = Registry("processor")


def register_processor(name: str, *aliases: str) -> Callable[[ProcessorFactory], ProcessorFactory]:
    return PROCESSORS.register(name, *aliases)
