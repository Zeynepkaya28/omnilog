"""Soyut arayüzler. Somut sınıflar bu sözleşmelere bağlıdır (Dependency Inversion)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Protocol, runtime_checkable

from omnilog.core.models import AnomalyEvent, LogEvent


class Processor(ABC):
    """Chain of Responsibility halkası. ``None`` dönerse olay düşürülür.

    ``critical=True`` olan bir işlemci hata verdiğinde zincir, olayın metin alanlarını karartır
    (ör. maskeleme başarısızsa ham veri sızmasın).
    """

    name: ClassVar[str] = "processor"
    critical: ClassVar[bool] = False

    @abstractmethod
    async def process(self, event: LogEvent) -> LogEvent | None: ...

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


class AnomalyDetector(ABC):
    """Anomali tespiti stratejisi. ``observe`` CPU-hafif ve senkron olmalıdır."""

    kind: ClassVar[str] = "anomaly"

    @abstractmethod
    def observe(self, event: LogEvent, now: float) -> list[AnomalyEvent]: ...


class Notifier(ABC):
    """Uyarı kanalı. Yalnızca tek bir gönderim denemesinden sorumludur (Single Responsibility);
    zaman aşımı, yeniden deneme ve devre kesici ``notifiers/decorators.py`` içindeki aynı arayüzü
    uygulayan katmanlarla dışarıdan eklenir (Decorator)."""

    @abstractmethod
    async def send(self, alert: AnomalyEvent) -> None: ...

    async def aclose(self) -> None:
        return None


@runtime_checkable
class GeoIPProvider(Protocol):
    """Takılabilir GeoIP arayüzü (MaxMind, IP2Location, statik tablo ...)."""

    def lookup(self, ip: str) -> dict[str, Any] | None: ...


class NotifierError(Exception):
    """Gönderim hatası. ``retryable=False`` ise yeniden denenmeden DLQ'ya gider (ör. HTTP 400)."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable
