"""Yapılandırma şemaları.

Çekirdek şema yalnızca iskeleti doğrular. İşlemci/dedektör/kanal seçenekleri her bileşenin kendi
``Options`` modeliyle, bileşen kurulurken doğrulanır; böylece yeni bir eklenti şemaya dokunmadan
kendi seçeneklerini getirebilir.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from omnilog.core.models import Severity

SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceConfig(BaseModel):
    """Bir log kaynağı. Bilinmeyen alanlar parser seçeneği olarak parser'a iletilir."""

    model_config = ConfigDict(extra="allow")

    id: str
    format: str | None = None

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        if not SOURCE_ID_RE.match(value):
            raise ValueError(f"geçersiz kaynak id: {value!r}")
        return value

    @property
    def parser_options(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


class RouteConfig(_Strict):
    severity: Severity | Literal["*"]
    channels: list[str]


class RetryConfig(_Strict):
    max_attempts: int = Field(default=5, ge=1, le=5)
    base_delay_seconds: float = Field(default=0.5, ge=0)
    max_delay_seconds: float = Field(default=30.0, ge=0)
    timeout_seconds: float = Field(default=10.0, gt=0)
    jitter: bool = True


class CircuitBreakerConfig(_Strict):
    """Art arda ``failure_threshold`` yeniden denenebilir hatadan sonra kanal ``reset_seconds``
    boyunca denenmez; ardından tek bir deneme gönderimi yapılır. Kanal bazında
    ``circuit_breaker: false`` ya da ``circuit_breaker: {failure_threshold: 3}`` ile ezilebilir."""

    enabled: bool = True
    failure_threshold: int = Field(default=5, ge=1)
    reset_seconds: float = Field(default=60.0, gt=0)

    def for_channel(self, override: Any) -> CircuitBreakerConfig:
        """Kanalın ``circuit_breaker`` alanını bu genel ayarın üstüne uygular."""
        if override is None:
            return self
        if override is False:
            return self.model_copy(update={"enabled": False})
        if isinstance(override, dict):
            return CircuitBreakerConfig.model_validate({**self.model_dump(), **override})
        raise ValueError("circuit_breaker yalnızca false ya da sözlük olabilir")


class DeadLetterConfig(_Strict):
    max_items: int = Field(default=1000, ge=1)
    path: str | None = None


class AlertsConfig(_Strict):
    cooldown_seconds: float = Field(default=300.0, ge=0)
    routes: list[RouteConfig] = Field(default_factory=list)
    channels: dict[str, dict[str, Any]] = Field(default_factory=dict)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    circuit_breaker: CircuitBreakerConfig = Field(default_factory=CircuitBreakerConfig)
    dead_letter: DeadLetterConfig = Field(default_factory=DeadLetterConfig)
    channel_queue_size: int = Field(default=1000, ge=1)

    @model_validator(mode="after")
    def _channel_breakers_valid(self) -> AlertsConfig:
        for name, options in self.channels.items():
            try:
                self.circuit_breaker.for_channel(options.get("circuit_breaker"))
            except (ValueError, ValidationError) as exc:
                raise ValueError(f"alerts.channels.{name}.circuit_breaker geçersiz: {exc}") from None
        return self

    @model_validator(mode="after")
    def _routes_reference_channels(self) -> AlertsConfig:
        for route in self.routes:
            missing = [c for c in route.channels if c not in self.channels]
            if missing:
                raise ValueError(f"rota tanımsız kanallara işaret ediyor: {missing}")
        return self


class HttpIngestConfig(_Strict):
    host: str = "0.0.0.0"
    port: int = 8080
    default_source: str = "http"
    max_body_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    max_batch_records: int = Field(default=10_000, ge=1)


class SyslogIngestConfig(_Strict):
    enabled: bool = False
    host: str = "0.0.0.0"
    udp_port: int | None = 5514
    tcp_port: int | None = 5514
    source_id: str | None = None


class FileIngestConfig(_Strict):
    path: str
    source_id: str
    from_beginning: bool = False
    poll_interval_seconds: float = Field(default=0.5, gt=0)


class IngestConfig(_Strict):
    queue_size: int = Field(default=10_000, ge=1)
    workers: int = Field(default=1, ge=1, le=64)
    http: HttpIngestConfig = Field(default_factory=HttpIngestConfig)
    syslog: SyslogIngestConfig = Field(default_factory=SyslogIngestConfig)
    files: list[FileIngestConfig] = Field(default_factory=list)


class EngineConfig(_Strict):
    failure_mode: Literal["fail_open", "fail_closed"] = "fail_open"


class UiConfig(_Strict):
    """Web paneli (salt okunur, kimlik doğrulamasız)."""

    enabled: bool = True
    max_logs: int = Field(default=1000, ge=10, le=100_000)
    max_anomalies: int = Field(default=200, ge=10, le=10_000)


class LoggingConfig(_Strict):
    level: str = "INFO"


DEFAULT_PIPELINE: list[dict[str, Any]] = [{"filter": {}}, {"mask": {}}, {"enrich": {}}, {"anomaly": {}}]


class OmniLogConfig(_Strict):
    sources: list[SourceConfig] = Field(default_factory=list)
    pipeline: list[dict[str, Any]] = Field(default_factory=lambda: [dict(s) for s in DEFAULT_PIPELINE])
    alerts: AlertsConfig = Field(default_factory=AlertsConfig)
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    engine: EngineConfig = Field(default_factory=EngineConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    plugins: list[str] = Field(default_factory=list)

    @field_validator("pipeline")
    @classmethod
    def _one_key_per_step(cls, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for i, step in enumerate(steps):
            if len(step) != 1:
                raise ValueError(f"pipeline[{i}] tam olarak bir anahtar içermeli, bulundu: {list(step)}")
            (name, options), = step.items()
            if options is not None and not isinstance(options, dict):
                raise ValueError(f"pipeline[{i}].{name} seçenekleri bir sözlük olmalı")
        return steps

    @model_validator(mode="after")
    def _unique_sources(self) -> OmniLogConfig:
        ids = [s.id for s in self.sources]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"tekrarlanan kaynak id: {sorted(dupes)}")
        return self
