"""Composition root: tüm bileşenler yapılandırmadan burada kurulur ve birbirine bağlanır.

Testler saat, rastgele sayı üreteci, ``sleep`` ve HTTP istemcisini enjekte edebilir; böylece
retry/cooldown/pencere davranışı deterministik doğrulanır.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import random
import time
from collections.abc import Callable, Mapping

import httpx

from omnilog.config.schema import OmniLogConfig
from omnilog.core.bus import EventBus
from omnilog.core.interfaces import Notifier
from omnilog.ingest.filetail import FileTailer
from omnilog.ingest.service import IngestService
from omnilog.ingest.syslog import SyslogServer
from omnilog.notifiers import NOTIFIERS, AlertManager, ChannelWorker, DeadLetterQueue, NotifierContext, RetryPolicy
from omnilog.notifiers.circuit import BreakerSettings
from omnilog.notifiers.delivery import Sleep
from omnilog.observability.activity import ActivityStore
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.parsers.factory import ParserFactory
from omnilog.pipeline import BuildContext, build_pipeline
from omnilog.core.bus import Topics

logger = logging.getLogger("omnilog.app")


def load_plugins(modules: list[str]) -> None:
    for name in modules:
        importlib.import_module(name)
        logger.info("eklenti yüklendi", extra={"plugin": name})


class OmniLogApp:
    def __init__(
        self,
        config: OmniLogConfig,
        *,
        metrics: OmniLogMetrics | None = None,
        http_client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: Callable[[], float] = random.random,
        sleep: Sleep = asyncio.sleep,
        notifier_overrides: Mapping[str, Notifier] | None = None,
    ) -> None:
        load_plugins(config.plugins)
        self.config = config
        self.metrics = metrics or OmniLogMetrics()
        self.bus = EventBus()
        self._started_at = time.monotonic()
        self._owns_http = http_client is None
        self.http = http_client or httpx.AsyncClient(timeout=config.alerts.retry.timeout_seconds)

        self.factory = ParserFactory(config.sources, metrics=self.metrics)
        ctx = BuildContext(bus=self.bus, metrics=self.metrics, clock=clock, rng=rng)
        self.pipeline = build_pipeline(config.pipeline, ctx, config.engine.failure_mode)
        self.ingest = IngestService(
            self.factory, self.pipeline, self.bus, self.metrics,
            queue_size=config.ingest.queue_size, workers=config.ingest.workers,
        )

        alerts = config.alerts
        self.dlq = DeadLetterQueue(alerts.dead_letter.max_items, alerts.dead_letter.path, self.metrics)
        self.alert_manager = AlertManager(
            self.bus, alerts.routes, cooldown_seconds=alerts.cooldown_seconds, clock=clock, metrics=self.metrics
        )
        # Panel deposu AlertManager'dan önce abone olur: anomali kaydı yönlendirmeden önce oluşur.
        self.activity: ActivityStore | None = None
        if config.ui.enabled:
            self.activity = ActivityStore(
                self.bus, self.metrics, max_logs=config.ui.max_logs, max_anomalies=config.ui.max_anomalies
            )
            self.activity.attach()
        self.alert_manager.attach()
        policy = RetryPolicy(
            max_attempts=alerts.retry.max_attempts,
            base_delay=alerts.retry.base_delay_seconds,
            max_delay=alerts.retry.max_delay_seconds,
            timeout=alerts.retry.timeout_seconds,
            jitter=alerts.retry.jitter,
        )
        nctx = NotifierContext(http=self.http, timeout_seconds=alerts.retry.timeout_seconds)
        overrides = dict(notifier_overrides or {})
        self.channels: dict[str, ChannelWorker] = {}
        for name, options in alerts.channels.items():
            opts = dict(options)
            kind = str(opts.pop("type", name))
            cb = alerts.circuit_breaker.for_channel(opts.pop("circuit_breaker", None))
            breaker = BreakerSettings(cb.failure_threshold, cb.reset_seconds) if cb.enabled else None
            notifier = overrides.get(name) or NOTIFIERS.get(kind)(opts, nctx)
            worker = ChannelWorker(
                name, notifier, policy, self.dlq, self.metrics,
                queue_size=alerts.channel_queue_size, sleep=sleep, rng=rng, bus=self.bus,
                breaker=breaker, clock=clock,
            )
            self.bus.subscribe(Topics.ALERT_ROUTED, worker.on_routed)
            self.channels[name] = worker

        self.syslog: SyslogServer | None = None
        sys_cfg = config.ingest.syslog
        if sys_cfg.enabled:
            self.syslog = SyslogServer(
                self.ingest, host=sys_cfg.host, udp_port=sys_cfg.udp_port, tcp_port=sys_cfg.tcp_port,
                source_id=sys_cfg.source_id or self._default_syslog_source(),
            )
        self.tailers = [
            FileTailer(f.path, f.source_id, self.ingest, from_beginning=f.from_beginning, poll_interval=f.poll_interval_seconds)
            for f in config.ingest.files
        ]

    def _default_syslog_source(self) -> str:
        for src in self.config.sources:
            if src.format and src.format.lower() in {"syslog", "rfc5424", "rfc3164"}:
                return src.id
        return "syslog"

    def uptime(self) -> float:
        return time.monotonic() - self._started_at

    async def start(self) -> None:
        await self.pipeline.start()
        if self.activity is not None:
            await self.activity.start()
        for worker in self.channels.values():
            await worker.start()
        await self.ingest.start()
        if self.syslog is not None:
            await self.syslog.start()
        for tailer in self.tailers:
            await tailer.start()
        logger.info("OmniLog başladı", extra={"channels": list(self.channels), "sources": [s.id for s in self.config.sources]})

    async def stop(self) -> None:
        for tailer in self.tailers:
            await tailer.stop()
        if self.syslog is not None:
            await self.syslog.stop()
        await self.ingest.stop()
        for worker in self.channels.values():
            await worker.stop()
        await self.pipeline.stop()
        if self.activity is not None:
            await self.activity.stop()
        if self._owns_http:
            await self.http.aclose()
        logger.info("OmniLog durdu")

