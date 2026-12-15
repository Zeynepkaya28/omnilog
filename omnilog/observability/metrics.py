"""Bağımlılıksız, minimal Prometheus metrik kaydı.

``prometheus_client`` yerine küçük bir uygulama tercih edildi: test izolasyonu için her uygulama
örneği kendi ``MetricsRegistry``'sini alır ve sıcak yolda kilit/yansıma maliyeti yoktur.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

LabelKey = tuple[tuple[str, str], ...]



def _key(labels: dict[str, str]) -> LabelKey:
    return tuple(sorted(labels.items()))


def _fmt_labels(key: LabelKey) -> str:
    if not key:
        return ""
    inner = ",".join(f'{k}="{_escape(v)}"' for k, v in key)
    return "{" + inner + "}"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _fmt_value(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


@dataclass
class _Metric:
    name: str
    help: str
    kind: str
    values: dict[LabelKey, float] = field(default_factory=dict)

    def value(self, **labels: str) -> float:
        return self.values.get(_key(labels), 0.0)

    def total(self) -> float:
        return float(sum(self.values.values()))

    def by_label(self, label: str) -> dict[str, float]:
        """Tek bir etikete göre toplar: ``{"queue_full": 3, "self_ingest": 1}``."""
        out: dict[str, float] = {}
        for key, val in self.values.items():
            name = dict(key).get(label, "")
            out[name] = out.get(name, 0.0) + val
        return out

    def render(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} {self.kind}"]
        for key, val in sorted(self.values.items()):
            lines.append(f"{self.name}{_fmt_labels(key)} {_fmt_value(val)}")
        return lines


class Counter(_Metric):
    def __init__(self, name: str, help: str) -> None:
        super().__init__(name, help, "counter")

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        key = _key(labels)
        self.values[key] = self.values.get(key, 0.0) + amount


class Gauge(_Metric):
    def __init__(self, name: str, help: str) -> None:
        super().__init__(name, help, "gauge")
        self._callbacks: dict[LabelKey, Callable[[], float]] = {}

    def set(self, value: float, **labels: str) -> None:
        self.values[_key(labels)] = value

    def set_function(self, fn: Callable[[], float], **labels: str) -> None:
        self._callbacks[_key(labels)] = fn

    def value(self, **labels: str) -> float:
        key = _key(labels)
        if key in self._callbacks:
            return float(self._callbacks[key]())
        return self.values.get(key, 0.0)

    def render(self) -> list[str]:
        for key, fn in self._callbacks.items():
            self.values[key] = float(fn())
        return super().render()


class Summary(_Metric):
    """Toplam ve sayı tutan basit özet (``_sum`` / ``_count``)."""

    def __init__(self, name: str, help: str) -> None:
        super().__init__(name, help, "summary")
        self.counts: dict[LabelKey, int] = {}

    def observe(self, value: float, **labels: str) -> None:
        key = _key(labels)
        self.values[key] = self.values.get(key, 0.0) + value
        self.counts[key] = self.counts.get(key, 0) + 1

    def render(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} summary"]
        for key in sorted(self.values):
            lines.append(f"{self.name}_sum{_fmt_labels(key)} {_fmt_value(self.values[key])}")
            lines.append(f"{self.name}_count{_fmt_labels(key)} {self.counts[key]}")
        return lines


M = TypeVar("M", bound=_Metric)


class MetricsRegistry:
    def __init__(self) -> None:
        self._metrics: dict[str, _Metric] = {}

    def counter(self, name: str, help: str) -> Counter:
        return self._get_or_create(name, lambda: Counter(name, help), Counter)

    def gauge(self, name: str, help: str) -> Gauge:
        return self._get_or_create(name, lambda: Gauge(name, help), Gauge)

    def summary(self, name: str, help: str) -> Summary:
        return self._get_or_create(name, lambda: Summary(name, help), Summary)

    def _get_or_create(self, name: str, factory: Callable[[], M], cls: type[M]) -> M:
        existing = self._metrics.get(name)
        if existing is None:
            created = factory()
            self._metrics[name] = created
            return created
        if not isinstance(existing, cls):
            raise TypeError(f"{name} farklı türde kayıtlı")
        return existing

    def render(self) -> str:
        lines: list[str] = []
        for name in sorted(self._metrics):
            lines.extend(self._metrics[name].render())
        return "\n".join(lines) + "\n"


class OmniLogMetrics:
    """OmniLog'un tüm metrikleri tek yerde; bileşenlere enjekte edilir."""

    def __init__(self, registry: MetricsRegistry | None = None) -> None:
        r = self.registry = registry or MetricsRegistry()
        self.events_received = r.counter("omnilog_events_received_total", "Kuyruğa alınan ham kayıt sayısı")
        self.events_processed = r.counter("omnilog_events_processed_total", "Pipeline'ı tamamlayan olaylar")
        self.events_dropped = r.counter("omnilog_events_dropped_total", "Düşürülen olaylar (reason etiketiyle)")
        self.parse_errors = r.counter("omnilog_parse_errors_total", "RawTextParser'a düşen kayıtlar")
        self.processing_errors = r.counter("omnilog_processing_errors_total", "İşlemci hataları")
        self.anomalies = r.counter("omnilog_anomalies_total", "Tespit edilen anomaliler")
        self.alerts = r.counter("omnilog_alerts_total", "Uyarı gönderim sonuçları")
        self.alerts_suppressed = r.counter("omnilog_alerts_suppressed_total", "Cooldown ile susturulan uyarılar")
        self.alerts_unrouted = r.counter("omnilog_alerts_unrouted_total", "Hiçbir rotaya uymayan uyarılar")
        self.alert_retries = r.counter("omnilog_alert_retries_total", "Uyarı yeniden denemeleri")
        self.circuit_state = r.gauge("omnilog_circuit_state", "Kanal devre kesici durumu (0 kapalı, 1 yarı açık, 2 açık)")
        self.circuit_transitions = r.counter("omnilog_circuit_transitions_total", "Devre kesici durum geçişleri")
        self.dead_letters = r.counter("omnilog_dead_letters_total", "DLQ'ya düşen uyarılar")
        self.queue_depth = r.gauge("omnilog_ingest_queue_depth", "Ingest kuyruğundaki kayıt sayısı")
        self.queue_capacity = r.gauge("omnilog_ingest_queue_capacity", "Ingest kuyruğu kapasitesi")
        self.processing_seconds = r.summary("omnilog_processing_seconds", "Parse+pipeline süresi")

    def render(self) -> str:
        return self.registry.render()
