"""Uçtan uca: log üret → anomali → sahte webhook alıcısına imzalı istek düşmesi."""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from examples.log_generator import anomaly_burst, normal_events
from omnilog.app import OmniLogApp
from omnilog.config import load_config_text
from omnilog.ingest.http import create_api
from omnilog.notifiers.webhook import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify_signature
from tests.conftest import FakeClock

SECRET = "e2e-test-secret"
CONFIG = """
sources:
  - id: payment-api
    format: json
pipeline:
  - filter: { min_level: INFO, sample: { DEBUG: 0.1 } }
  - mask: { rules: [password, token, credit_card, email, tckn, iban], mode: partial }
  - enrich: { environment: prod }
  - anomaly:
      detectors:
        - threshold: { level: ERROR, count: 50, window_seconds: 60 }
        - rate_spike: { sigma: 3, window_seconds: 60, history: 30 }
alerts:
  cooldown_seconds: 300
  routes:
    - severity: CRITICAL
      channels: [webhook, slack]
    - severity: WARNING
      channels: [slack]
  channels:
    webhook: { url: ${ALERT_WEBHOOK_URL}, secret: ${WEBHOOK_SECRET} }
    slack: { webhook_url: ${SLACK_WEBHOOK_URL} }
  retry: { max_attempts: 3, base_delay_seconds: 0, jitter: false }
"""


def make_receiver() -> tuple[FastAPI, list[dict[str, Any]]]:
    received: list[dict[str, Any]] = []
    api = FastAPI()

    @api.post("/hook")
    async def hook(request: Request) -> JSONResponse:
        body = await request.body()
        ok = verify_signature(SECRET, body, request.headers[TIMESTAMP_HEADER], request.headers[SIGNATURE_HEADER])
        received.append({"path": "hook", "verified": ok, "body": json.loads(body)})
        return JSONResponse({"ok": ok}, status_code=200 if ok else 401)

    @api.post("/slack")
    async def slack(request: Request) -> JSONResponse:
        received.append({"path": "slack", "body": await request.json()})
        return JSONResponse({"ok": True})

    return api, received


async def test_logs_to_anomaly_to_signed_webhook() -> None:
    receiver, received = make_receiver()
    env = {
        "ALERT_WEBHOOK_URL": "http://receiver/hook",
        "SLACK_WEBHOOK_URL": "http://receiver/slack",
        "WEBHOOK_SECRET": SECRET,
    }
    clock = FakeClock()
    outbound = httpx.AsyncClient(transport=httpx.ASGITransport(app=receiver), base_url="http://receiver")
    app = OmniLogApp(load_config_text(CONFIG, env=env), http_client=outbound, clock=clock)
    await app.start()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_api(app)), base_url="http://omnilog") as c:
            # 1) normal trafik: uyarı yok
            normal = "\n".join(json.dumps(e) for e in normal_events(200) if e["level"] != "ERROR")
            r = await c.post("/ingest?source=payment-api", content=normal, headers={"Content-Type": "application/x-ndjson"})
            assert r.status_code == 202
            await app.ingest.drain()
            assert received == []

            # 2) anomali: 60 ERROR → eşik (50) aşılır → CRITICAL → webhook + slack
            burst = "\n".join(json.dumps(e) for e in anomaly_burst(60))
            await c.post("/ingest?source=payment-api", content=burst, headers={"Content-Type": "application/x-ndjson"})
            await app.ingest.drain()
            for worker in app.channels.values():
                await worker.queue.join()

            # 3) cooldown: aynı tür+kaynak için ikinci patlama yeni uyarı üretmez
            clock.advance(120)
            await c.post("/ingest?source=payment-api", content=burst, headers={"Content-Type": "application/x-ndjson"})
            await app.ingest.drain()
            for worker in app.channels.values():
                await worker.queue.join()
            metrics = (await c.get("/metrics")).text
    finally:
        await app.stop()
        await outbound.aclose()

    hooks = [r for r in received if r["path"] == "hook"]
    slacks = [r for r in received if r["path"] == "slack"]
    assert len(hooks) == 1 and len(slacks) == 1
    assert hooks[0]["verified"] is True
    anomaly = hooks[0]["body"]["anomaly"]
    assert anomaly["kind"] == "error_threshold" and anomaly["source"] == "payment-api"
    assert anomaly["severity"] == "CRITICAL" and anomaly["observed"] >= 50
    assert 1 <= len(anomaly["samples"]) <= 5
    dumped = json.dumps(received)
    assert "4111 1111 1111 1111" not in dumped and "4111111111111111" not in dumped
    assert "************1111" in dumped
    assert 'omnilog_alerts_total{channel="webhook",status="sent"} 1' in metrics
    assert 'omnilog_alerts_suppressed_total{kind="error_threshold"}' in metrics


async def test_failing_receiver_ends_in_dead_letter_queue() -> None:
    api = FastAPI()

    @api.post("/hook")
    async def down() -> JSONResponse:
        return JSONResponse({"err": "down"}, status_code=503)

    env = {"ALERT_WEBHOOK_URL": "http://receiver/hook", "SLACK_WEBHOOK_URL": "http://receiver/hook", "WEBHOOK_SECRET": SECRET}
    outbound = httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://receiver")
    app = OmniLogApp(load_config_text(CONFIG, env=env), http_client=outbound)
    await app.start()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_api(app)), base_url="http://omnilog") as c:
            burst = "\n".join(json.dumps(e) for e in anomaly_burst(55))
            await c.post("/ingest?source=payment-api", content=burst, headers={"Content-Type": "application/x-ndjson"})
            await app.ingest.drain()
            for worker in app.channels.values():
                await worker.queue.join()
            dl = (await c.get("/alerts/dead-letter")).json()
    finally:
        await app.stop()
        await outbound.aclose()
    assert dl["count"] == 2  # webhook + slack, her biri 3 denemeden sonra
    assert {i["channel"] for i in dl["items"]} == {"webhook", "slack"}
    assert all(i["attempts"] == 3 for i in dl["items"])
