"""Dedektör kaydı ve sınırlı bellekli anahtar → durum deposu."""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Generic, Literal, TypeVar

from omnilog.core.interfaces import AnomalyDetector
from omnilog.core.models import LogEvent
from omnilog.core.registry import Registry

DetectorFactory = Callable[[Mapping[str, Any]], AnomalyDetector]
DETECTORS: Registry[DetectorFactory] = Registry("detector")

GroupBy = Literal["source", "service"]
S = TypeVar("S")


def register_detector(name: str, *aliases: str) -> Callable[[DetectorFactory], DetectorFactory]:
    return DETECTORS.register(name, *aliases)


class KeyedState(Generic[S]):
    """LRU sınırlı durum deposu: ``max_keys`` aşıldığında en uzun süredir görülmeyen anahtar atılır.

    Böylece rastgele kaynak id'leri gönderen bir istemci dedektör belleğini şişiremez.
    """

    def __init__(self, factory: Callable[[], S], max_keys: int = 10_000) -> None:
        self._factory = factory
        self._max = max_keys
        self._data: OrderedDict[str, S] = OrderedDict()

    def get(self, key: str) -> S:
        state = self._data.get(key)
        if state is None:
            state = self._factory()
            self._data[key] = state
            if len(self._data) > self._max:
                self._data.popitem(last=False)
        else:
            self._data.move_to_end(key)
        return state

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, key: object) -> bool:
        return key in self._data


def group_key(event: LogEvent, group_by: GroupBy) -> str:
    if group_by == "service":
        service = event.attributes.get("service")
        if isinstance(service, str) and service:
            return service
    return event.source


def sample_dict(event: LogEvent) -> dict[str, Any]:
    return {
        "timestamp": event.timestamp.isoformat(),
        "level": event.level.name,
        "message": event.message[:1000],
        "attributes": event.attributes,
    }


class SampleBuffer:
    def __init__(self, size: int = 5) -> None:
        self.items: deque[LogEvent] = deque(maxlen=size)

    def add(self, event: LogEvent) -> None:
        self.items.append(event)

    def dump(self) -> list[dict[str, Any]]:
        return [sample_dict(e) for e in self.items]


def wall_window(seconds: float) -> tuple[datetime, datetime]:
    end = datetime.now(timezone.utc)
    return end - timedelta(seconds=seconds), end
