from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosmtplib
import httpx
import pytest
import respx

from omnilog.config.schema import RouteConfig
from omnilog.core.bus import EventBus, Topics
from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.models import AnomalyEvent, Severity
from omnilog.notifiers import NOTIFIERS, AlertManager, ChannelWorker, DeadLetterQueue, NotifierContext, RetryPolicy, RoutedAlert
from omnilog.notifiers.email import EmailNotifier, EmailOptions, build_message
from omnilog.notifiers.slack import build_blocks
from omnilog.notifiers.webhook import SIGNATURE_HEADER, TIMESTAMP_HEADER, WebhookNotifier, WebhookOptions, sign, verify_signature
from omnilog.observability.metrics import OmniLogMetrics
from tests.conftest import FakeClock

SLACK_URL = "https://hooks.slack.test/services/T000/B000/XXX"
HOOK_URL = "https://receiver.test/alerts"


def anomaly(kind: str = "error_threshold", source: str = "payment-api", severity: Severity = Severity.CRITICAL) -> AnomalyEvent:
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    return AnomalyEvent(
        kind=kind, source=source, observed=57, threshold=50, window_start=now, window_end=now,
        severity=severity, description="60 sn içinde 50+ ERROR",
        samples=[{"timestamp": "t", "level": "ERROR", "message": "card ************1111 declined"}],
    )


class Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


@pytest.fixture
async def http() -> Any:
    async with httpx.AsyncClient() as client:
        yield client


def worker(notifier: Notifier, metrics: OmniLogMetrics, sleeps: Sleeps, *, timeout: float = 1.0, dlq: DeadLetterQueue | None = None, name: str = "ch") -> ChannelWorker:
    return ChannelWorker(
        name, notifier, RetryPolicy(max_attempts=5, base_delay=0.5, max_delay=4, timeout=timeout, jitter=False),
        dlq if dlq is not None else DeadLetterQueue(metrics=metrics), metrics, sleep=sleeps,
    )


# --- Slack --------------------------------------------------------------------------------------


def test_slack_block_kit_payload() -> None:
    a = anomaly()
    a.suppressed_count = 3
    payload = build_blocks(a)
    assert payload["text"] == "[CRITICAL] error_threshold @ payment-api"
    types = [b["type"] for b in payload["blocks"]]
    assert types == ["header", "section", "section", "section", "context"]
    assert "************1111" in json.dumps(payload)
    assert "3 tekrar susturuldu" in payload["blocks"][-1]["elements"][0]["text"]


@respx.mock
async def test_slack_retries_5xx_then_succeeds(http: httpx.AsyncClient, metrics: OmniLogMetrics) -> None:
    route = respx.post(SLACK_URL).mock(side_effect=[httpx.Response(503), httpx.Response(429), httpx.Response(200, text="ok")])
    notifier = NOTIFIERS.get("slack")({"webhook_url": SLACK_URL, "channel": "#alerts"}, NotifierContext(http))
    sleeps = Sleeps()
    w = worker(notifier, metrics, sleeps, name="slack")
    assert await w.deliver(anomaly()) is True
    assert route.call_count == 3
    assert sleeps.delays == [0.5, 1.0]  # üstel geri çekilme
    body = json.loads(route.calls[-1].request.content)
    assert body["channel"] == "#alerts" and body["blocks"][0]["type"] == "header"
    assert metrics.alerts.value(channel="slack", status="sent") == 1
    assert metrics.alert_retries.value(channel="slack") == 2


@respx.mock
async def test_slack_4xx_is_not_retried(http: httpx.AsyncClient, metrics: OmniLogMetrics) -> None:
    route = respx.post(SLACK_URL).mock(return_value=httpx.Response(400, text="invalid_payload"))
    w = worker(NOTIFIERS.get("slack")({"webhook_url": SLACK_URL}, NotifierContext(http)), metrics, Sleeps())
    assert await w.deliver(anomaly()) is False
    assert route.call_count == 1 and len(w.dlq) == 1
    assert "HTTP 400" in w.dlq.items[0]["error"]


@respx.mock
async def test_http_timeout_retries_until_dead_letter(http: httpx.AsyncClient, metrics: OmniLogMetrics, tmp_path: Path) -> None:
    route = respx.post(HOOK_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    dlq = DeadLetterQueue(path=str(tmp_path / "dlq" / "dead.jsonl"), metrics=metrics)
    sleeps = Sleeps()
    n = NOTIFIERS.get("webhook")({"url": HOOK_URL, "secret": "s3cret"}, NotifierContext(http))
    w = worker(n, metrics, sleeps, dlq=dlq, name="webhook")
    assert await w.deliver(anomaly()) is False
    assert route.call_count == 5  # en fazla 5 deneme
    assert sleeps.delays == [0.5, 1.0, 2.0, 4.0]  # max_delay=4 ile sınırlı
    assert dlq.items[0]["attempts"] == 5 and "zaman aşımı" in dlq.items[0]["error"]
    line = json.loads((tmp_path / "dlq" / "dead.jsonl").read_text(encoding="utf-8"))
    assert line["channel"] == "webhook" and line["alert"]["kind"] == "error_threshold"
    assert metrics.dead_letters.value(channel="webhook") == 1


class Hanging(Notifier):
    def __init__(self) -> None:
        self.calls = 0

    async def send(self, alert: AnomalyEvent) -> None:
        self.calls += 1
        await asyncio.sleep(10)


async def test_per_attempt_timeout_enforced(metrics: OmniLogMetrics) -> None:
    n = Hanging()
    w = worker(n, metrics, Sleeps(), timeout=0.01)
    assert await w.deliver(anomaly()) is False
    assert n.calls == 5 and "TimeoutError" in w.dlq.items[0]["error"]


def test_backoff_with_jitter_bounds() -> None:
    p = RetryPolicy(base_delay=1, max_delay=10, jitter=True)
    assert p.backoff(1, rng=lambda: 0.0) == 0.5 and p.backoff(1, rng=lambda: 1.0) == 1.0
    assert p.backoff(10, rng=lambda: 1.0) == 10


# --- Webhook ------------------------------------------------------------------------------------


@respx.mock
async def test_webhook_sends_signed_request(http: httpx.AsyncClient) -> None:
    route = respx.post(HOOK_URL).mock(return_value=httpx.Response(204))
    n = WebhookNotifier(WebhookOptions(url=HOOK_URL, secret="s3cret", headers={"X-Team": "ops"}), NotifierContext(http), clock=lambda: 1_700_000_000)  # type: ignore[arg-type]
    await n.send(anomaly())
    req = route.calls[0].request
    ts = req.headers[TIMESTAMP_HEADER]
    assert ts == "1700000000" and req.headers["X-Team"] == "ops"
    assert verify_signature("s3cret", req.content, ts, req.headers[SIGNATURE_HEADER], now=1_700_000_010)
    assert not verify_signature("wrong", req.content, ts, req.headers[SIGNATURE_HEADER], now=1_700_000_010)
    assert not verify_signature("s3cret", req.content + b" ", ts, req.headers[SIGNATURE_HEADER], now=1_700_000_010)
    assert not verify_signature("s3cret", req.content, ts, req.headers[SIGNATURE_HEADER], now=1_700_001_000)  # replay
    assert not verify_signature("s3cret", req.content, "nan-ish", "x")
    assert json.loads(req.content)["anomaly"]["source"] == "payment-api"


def test_sign_is_deterministic() -> None:
    assert sign("k", "1", b"{}") == sign("k", "1", b"{}") != sign("k", "2", b"{}")


# --- Email --------------------------------------------------------------------------------------


async def test_email_notifier_builds_and_sends(http: httpx.AsyncClient) -> None:
    sent: list[dict[str, Any]] = []

    async def fake_send(message: Any, **kwargs: Any) -> None:
        sent.append({"message": message, **kwargs})

    opts = EmailOptions(smtp_host="smtp.test", to=["oncall@example.com"], username="u", password="p")  # type: ignore[arg-type]
    n = EmailNotifier(opts, NotifierContext(http, timeout_seconds=3), send_func=fake_send)
    await n.send(anomaly())
    call = sent[0]
    assert call["hostname"] == "smtp.test" and call["password"] == "p" and call["timeout"] == 3
    msg = call["message"]
    assert msg["Subject"] == "[OmniLog][CRITICAL] error_threshold @ payment-api"
    assert "************1111" in msg.get_content()


async def test_email_refused_is_not_retryable(http: httpx.AsyncClient) -> None:
    async def refuse(message: Any, **kwargs: Any) -> None:
        raise aiosmtplib.SMTPRecipientsRefused([])

    async def bad_auth(message: Any, **kwargs: Any) -> None:
        raise aiosmtplib.SMTPAuthenticationError(535, "nope")

    opts = EmailOptions(smtp_host="h", to=["a@b.c"])
    for fn in (refuse, bad_auth):
        with pytest.raises(NotifierError) as info:
            await EmailNotifier(opts, NotifierContext(http), send_func=fn).send(anomaly())
        assert info.value.retryable is False


def test_email_registry_and_message_without_samples(http: httpx.AsyncClient) -> None:
    n = NOTIFIERS.get("smtp")({"smtp_host": "h", "to": ["x@y.z"]}, NotifierContext(http))
    assert isinstance(n, EmailNotifier)
    a = anomaly()
    a.samples = []
    assert "Örnek loglar" not in build_message(a, EmailOptions(smtp_host="h", to=["x@y.z"])).get_content()


# --- Worker / Observer --------------------------------------------------------------------------


class Recording(Notifier):
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[AnomalyEvent] = []
        self.fail = fail
        self.closed = False

    async def send(self, alert: AnomalyEvent) -> None:
        if self.fail:
            raise RuntimeError("down")
        self.sent.append(alert)

    async def aclose(self) -> None:
        self.closed = True


async def test_crashing_channel_does_not_affect_others(metrics: OmniLogMetrics) -> None:
    bus = EventBus()
    good, bad = Recording(), Recording(fail=True)
    workers = [worker(good, metrics, Sleeps(), name="good"), worker(bad, metrics, Sleeps(), name="bad")]
    for w in workers:
        bus.subscribe(Topics.ALERT_ROUTED, w.on_routed)
        await w.start()
    await bus.publish(Topics.ALERT_ROUTED, RoutedAlert(anomaly(), ("good", "bad")))
    await bus.publish(Topics.ALERT_ROUTED, RoutedAlert(anomaly(), ("bad",)))
    for w in workers:
        await w.stop()
        await w.stop()  # idempotent
    assert len(good.sent) == 1 and good.closed
    assert len(workers[1].dlq) == 2


async def test_channel_queue_full_goes_to_dlq(metrics: OmniLogMetrics) -> None:
    w = ChannelWorker("c", Recording(), RetryPolicy(), DeadLetterQueue(), metrics, queue_size=1)
    w.enqueue(anomaly())
    w.enqueue(anomaly())
    assert len(w.dlq) == 1 and w.dlq.items[0]["error"] == "kanal kuyruğu dolu"


def test_dlq_bad_path_does_not_crash(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    dlq = DeadLetterQueue(path=str(blocker / "sub" / "dlq.jsonl"))
    dlq.put("c", anomaly(), "err", 1)
    assert len(dlq) == 1


# --- AlertManager -------------------------------------------------------------------------------


ROUTES = [
    RouteConfig(severity=Severity.CRITICAL, channels=["slack", "email"]),
    RouteConfig(severity=Severity.WARNING, channels=["slack"]),
]


async def make_manager(clock: FakeClock, metrics: OmniLogMetrics, routes: list[RouteConfig] = ROUTES) -> tuple[AlertManager, list[RoutedAlert], EventBus]:
    bus = EventBus()
    routed: list[RoutedAlert] = []

    async def collect(r: RoutedAlert) -> None:
        routed.append(r)

    bus.subscribe(Topics.ALERT_ROUTED, collect)
    m = AlertManager(bus, routes, cooldown_seconds=300, clock=clock, metrics=metrics, max_keys=2)
    m.attach()
    return m, routed, bus


async def test_severity_routing(clock: FakeClock, metrics: OmniLogMetrics) -> None:
    _, routed, bus = await make_manager(clock, metrics)
    await bus.publish(Topics.ANOMALY_DETECTED, anomaly(severity=Severity.CRITICAL))
    await bus.publish(Topics.ANOMALY_DETECTED, anomaly(kind="rate_spike", severity=Severity.WARNING))
    await bus.publish(Topics.ANOMALY_DETECTED, anomaly(kind="info", severity=Severity.INFO))
    assert [r.channels for r in routed] == [("slack", "email"), ("slack",), ()]
    assert metrics.alerts_unrouted.value(severity="INFO") == 1


async def test_cooldown_dedupes_same_kind_and_source(clock: FakeClock, metrics: OmniLogMetrics) -> None:
    m, routed, _ = await make_manager(clock, metrics)
    await m.handle(anomaly())
    clock.advance(60)
    await m.handle(anomaly())
    await m.handle(anomaly())
    await m.handle(anomaly(source="other"))  # farklı kaynak → ayrı anahtar
    assert len(routed) == 2
    assert metrics.alerts_suppressed.value(kind="error_threshold") == 2
    clock.advance(241)  # cooldown bitti
    await m.handle(anomaly())
    assert len(routed) == 3 and routed[-1].alert.suppressed_count == 2


async def test_cooldown_allows_escalation(clock: FakeClock, metrics: OmniLogMetrics) -> None:
    m, routed, _ = await make_manager(clock, metrics)
    await m.handle(anomaly(severity=Severity.WARNING))
    await m.handle(anomaly(severity=Severity.CRITICAL))
    await m.handle(anomaly(severity=Severity.WARNING))
    assert [r.alert.severity for r in routed] == [Severity.WARNING, Severity.CRITICAL]


async def test_wildcard_route_and_bounded_state(clock: FakeClock, metrics: OmniLogMetrics) -> None:
    m, routed, _ = await make_manager(clock, metrics, routes=[RouteConfig(severity="*", channels=["webhook"]), *ROUTES])
    assert m.channels_for(Severity.CRITICAL) == ("webhook", "slack", "email")
    for s in "abc":
        await m.handle(anomaly(source=s))
    await m.handle(anomaly(source="a"))  # 'a' LRU'dan atıldı → yeniden gönderilir
    assert len(routed) == 4
