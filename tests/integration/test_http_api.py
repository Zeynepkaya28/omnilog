from __future__ import annotations

import json

import httpx

from omnilog.app import OmniLogApp
from omnilog.core.bus import Topics
from omnilog.core.models import LogEvent
from omnilog.ingest.http import create_api
from tests.fixtures.sample_logs import CSV_OK, JSON_OK, STACK_TRACE
from tests.integration.conftest import build_app


async def collect(app: OmniLogApp) -> list[LogEvent]:
    out: list[LogEvent] = []

    async def on(e: LogEvent) -> None:
        out.append(e)

    app.bus.subscribe(Topics.LOG_PROCESSED, on)
    return out


async def test_single_json_and_batch_array(app: OmniLogApp, client: httpx.AsyncClient) -> None:
    events = await collect(app)
    r = await client.post("/ingest?source=payment-api", content=JSON_OK, headers={"Content-Type": "application/json"})
    assert r.status_code == 202 and r.json() == {"accepted": 1}
    batch = [{"level": "info", "message": f"m{i}", "email": "ali.veli@example.com"} for i in range(3)]
    r = await client.post("/ingest", json=batch, headers={"X-Source-Id": "payment-api"})
    assert r.json() == {"accepted": 3}
    await app.ingest.drain()
    assert len(events) == 4
    assert events[0].attributes["environment"] == "test"
    assert all("ali.veli@example.com" not in json.dumps(e.to_dict()) for e in events)


async def test_ndjson_csv_and_plain_text(app: OmniLogApp, client: httpx.AsyncClient) -> None:
    events = await collect(app)
    nd = "\n".join(json.dumps({"level": "warn", "message": f"n{i}"}) for i in range(5)) + "\n\n"
    r = await client.post("/ingest?source=payment-api", content=nd, headers={"Content-Type": "application/x-ndjson"})
    assert r.json() == {"accepted": 5}
    csv_body = "timestamp,level,service,message\n" + CSV_OK + "\n"
    r = await client.post("/ingest?source=legacy-billing", content=csv_body, headers={"Content-Type": "text/csv"})
    assert r.json() == {"accepted": 2}  # başlık kuyruğa girer, parser atlar
    r = await client.post("/ingest?source=unknown-app", content="ERROR something odd", headers={"Content-Type": "text/plain"})
    assert r.status_code == 202
    await app.ingest.drain()
    assert len(events) == 7
    assert events[5].attributes["service"] == "billing"
    assert events[6].parse_error is True
    assert app.metrics.events_dropped.value(reason="skipped") == 1


async def test_multiline_stack_trace_via_json_is_masked(app: OmniLogApp, client: httpx.AsyncClient) -> None:
    events = await collect(app)
    await client.post("/ingest?source=payment-api", json={"level": "error", "message": STACK_TRACE})
    await app.ingest.drain()
    dumped = json.dumps(events[0].to_dict())
    assert "hunter2" not in dumped and "4111111111111111" not in dumped and "Traceback" in events[0].message


async def test_validation_errors(client: httpx.AsyncClient) -> None:
    assert (await client.post("/ingest?source=bad id", content="x")).status_code == 400
    r = await client.post("/ingest?source=omnilog-self", content="x")
    assert r.status_code == 400 and "öz-döngü" in r.json()["error"]
    assert (await client.post("/ingest?source=a", content="{bad", headers={"Content-Type": "application/json"})).status_code == 400
    assert (await client.post("/ingest?source=a", content="\n\n")).status_code == 400


async def test_body_and_batch_limits() -> None:
    app = build_app(extra="  http: { max_body_bytes: 2048, max_batch_records: 3 }\n")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_api(app)), base_url="http://x") as c:
        assert (await c.post("/ingest", content="a" * 5000)).status_code == 413
        assert (await c.post("/ingest", content="a\nb\nc\nd")).status_code == 413


async def test_queue_full_returns_429_and_counts_drops() -> None:
    app = build_app(queue_size=3)  # worker başlatılmadı → kuyruk boşalmaz
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_api(app)), base_url="http://x") as c:
        ok = await c.post("/ingest?source=payment-api", content="a\nb", headers={"Content-Type": "text/plain"})
        assert ok.status_code == 202
        full = await c.post("/ingest?source=payment-api", content="c\nd", headers={"Content-Type": "text/plain"})
        assert full.status_code == 429 and full.headers["Retry-After"] == "1"
        assert full.json() == {"error": "kuyruk dolu", "dropped": 2}
        assert app.ingest.queue.qsize() == 2  # ya hepsi ya hiçbiri
        assert app.metrics.events_dropped.value(reason="queue_full") == 2
        health = (await c.get("/health")).json()
        assert health["status"] == "ok" and health["queue_depth"] == 2
        await c.post("/ingest?source=payment-api", content="e")
        assert (await c.get("/health")).json()["status"] == "degraded"
        metrics = (await c.get("/metrics")).text
        assert 'omnilog_events_dropped_total{reason="queue_full"} 2' in metrics
        assert "omnilog_ingest_queue_depth 3" in metrics


async def test_metrics_and_dead_letter_endpoints(app: OmniLogApp, client: httpx.AsyncClient) -> None:
    await client.post("/ingest?source=payment-api", content=JSON_OK, headers={"Content-Type": "application/json"})
    await app.ingest.drain()
    r = await client.get("/metrics")
    assert r.headers["content-type"].startswith("text/plain")
    assert 'omnilog_events_processed_total{source="payment-api"} 1' in r.text
    dl = (await client.get("/alerts/dead-letter")).json()
    assert dl == {"count": 0, "items": []}


async def test_self_ingest_marker_is_dropped(app: OmniLogApp, client: httpx.AsyncClient) -> None:
    events = await collect(app)
    own = json.dumps({"level": "INFO", "message": "OmniLog başladı", "omnilog_internal": True})
    await client.post("/ingest?source=shipper", content=own, headers={"Content-Type": "application/json"})
    await app.ingest.drain()
    assert events == [] and app.metrics.events_dropped.value(reason="self_ingest") == 1


async def test_lifespan_starts_and_stops_app() -> None:
    app = build_app()
    api = create_api(app)
    async with api.router.lifespan_context(api):
        assert app.ingest._tasks
    assert not app.ingest._tasks
