from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest

from omnilog.app import OmniLogApp
from omnilog.config import load_config_text
from omnilog.config.loader import ConfigError
from omnilog.ingest.http import create_api
from omnilog.ui.api import REDACTED, event_stream, redact_config
from tests.conftest import make_event
from tests.integration.conftest import BASE_CONFIG, build_app

SECRETS_CONFIG = """
alerts:
  routes:
    - severity: CRITICAL
      channels: [hook]
  channels:
    hook: { type: webhook, url: "${HOOK_URL}", secret: "${HOOK_SECRET}" }
"""
ENV = {"HOOK_URL": "https://receiver.test/path?key=abc", "HOOK_SECRET": "s3cr3t-value"}


async def _client(app: OmniLogApp) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_api(app)), base_url="http://omnilog")


@pytest.fixture
async def with_secrets() -> AsyncIterator[tuple[OmniLogApp, httpx.AsyncClient]]:
    cfg = load_config_text(BASE_CONFIG.replace("{queue_size}", "100") + SECRETS_CONFIG, env=ENV)
    app = OmniLogApp(cfg)
    await app.start()
    async with await _client(app) as c:
        yield app, c
    await app.stop()


async def test_static_pages_and_security_headers(client: httpx.AsyncClient) -> None:
    r = await client.get("/")
    assert r.status_code == 307 and r.headers["location"] == "/ui/"
    assert (await client.get("/ui")).headers["location"] == "/ui/"
    r = await client.get("/ui/")
    assert r.status_code == 200 and "/ui/static/home.js" in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    for name in ("core.js", "charts.js", "water.js", "seismo.js", "home.js", "app.css"):
        assert (await client.get(f"/ui/static/{name}")).status_code == 200


@pytest.mark.parametrize("page", ["overview", "logs", "anomalies", "config"])
async def test_each_module_has_its_own_page(client: httpx.AsyncClient, page: str) -> None:
    r = await client.get(f"/ui/{page}")
    assert r.status_code == 200
    assert f'src="/ui/static/{page}.js"' in r.text  # her sayfa kendi modülünü yükler
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert (await client.get(f"/ui/static/{page}.js")).status_code == 200


@pytest.mark.parametrize("path", ["/ui/nope", "/ui/login", "/ui/static/login.js"])
async def test_unknown_page_is_404(client: httpx.AsyncClient, path: str) -> None:
    assert (await client.get(path)).status_code == 404


@pytest.mark.parametrize("path", ["/ui/static/..%2Fapi.py", "/ui/static/missing.js", "/ui/static/%2E%2E%2F__init__.py"])
async def test_static_path_traversal_is_rejected(client: httpx.AsyncClient, path: str) -> None:
    assert (await client.get(path)).status_code == 404


async def test_session_needs_no_credentials(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/session")
    assert r.status_code == 200 and set(r.json()) == {"version"}


UI_TOKEN_YAML = """
ui:
  token: ${T}
"""


def test_ui_token_option_no_longer_exists() -> None:
    # Panel kimlik doğrulamasız; eski yapılandırmadaki ui.token sessizce yok sayılmaz, hata verir.
    with pytest.raises(ConfigError):
        load_config_text(BASE_CONFIG.replace("{queue_size}", "10") + UI_TOKEN_YAML, env={"T": "x"})


async def test_config_view_redacts_secrets(with_secrets: tuple[OmniLogApp, httpx.AsyncClient]) -> None:
    _, c = with_secrets
    r = await c.get("/api/config")
    body = r.text
    for secret in ENV.values():
        assert secret not in body
    data = r.json()
    hook = data["config"]["alerts"]["channels"]["hook"]
    assert hook == {"type": "webhook", "url": "https://receiver.test/…", "secret": REDACTED}
    assert "ui" not in data["config"]
    hook_status = data["channels"]["hook"]
    assert hook_status["type"] == "WebhookNotifier"
    assert hook_status["layers"] == ["RetryingNotifier", "CircuitBreakerNotifier", "TimeoutNotifier", "WebhookNotifier"]
    assert hook_status["circuit"] == {"state": "closed", "failure_threshold": 5, "failures": 0}
    overview = (await c.get("/api/overview")).json()
    assert overview["channels"]["hook"]["circuit"]["state"] == "closed"


def test_redact_config_edge_cases() -> None:
    assert redact_config({"smtp": {"username": "u", "password": "p", "port": 25}, "url": "not a url", "token": None}) == {
        "smtp": {"username": REDACTED, "password": REDACTED, "port": 25},
        "url": REDACTED,
        "token": None,
    }
    assert redact_config([{"api_key": "k"}, "x"]) == [{"api_key": REDACTED}, "x"]


async def test_overview_logs_and_anomalies(app: OmniLogApp, client: httpx.AsyncClient) -> None:
    lines = [{"level": "error", "message": f"payment failed for ali.veli@example.com #{i}"} for i in range(6)]
    lines.append({"level": "info", "message": "ok"})
    r = await client.post("/ingest?source=payment-api", json=lines)
    assert r.status_code == 202
    await app.ingest.drain()
    assert app.activity is not None
    app.activity.sample()
    app.activity.sample()

    ov = (await client.get("/api/overview")).json()
    assert ov["status"] == "ok" and ov["totals"]["processed"] == 7
    assert ov["sources"] == [{"source": "payment-api", "processed": 7.0}]
    assert ov["levels"]["ERROR"] == 6 and ov["levels"]["FATAL"] == 0
    assert ov["queue"] == {"depth": 0, "capacity": 1000} and len(ov["series"]) >= 1

    logs = (await client.get("/api/logs", params={"min_level": "error", "q": "#5"})).json()
    assert [e["level"] for e in logs["items"]] == ["ERROR"] and logs["sources"] == ["payment-api"]
    assert logs["items"][0]["level_value"] == 40
    assert "ali.veli@example.com" not in json.dumps(logs)
    assert len((await client.get("/api/logs", params={"source": "yok"})).json()["items"]) == 0
    assert (await client.get("/api/logs", params={"min_level": "LOUD"})).status_code == 400

    an = (await client.get("/api/anomalies")).json()
    assert an["items"][0]["kind"] == "error_threshold"
    assert an["items"][0]["status"] == "unrouted"  # rota tanımlı değil
    assert an["suppressed_total"] == 0 and an["dead_letters"] == []
    assert "ali.veli@example.com" not in json.dumps(an)


async def test_event_stream_frames(app: OmniLogApp) -> None:
    store = app.activity
    assert store is not None
    client = store.open_stream()
    checks = iter([False, False, False, True])

    async def disconnected() -> bool:
        return next(checks)

    for i in range(3):
        client.push_log(make_event(f"m{i}"))
    client.push_update({"type": "anomaly", "data": {"id": "x"}})
    gen = event_stream(store, client, disconnected, batch_interval=0, heartbeat=0.01, max_batch=2)
    frames = [f async for f in gen]
    assert frames[0].startswith("retry: 3000\n\n:") and len(frames[0]) > 2048  # vekil tamponunu boşaltır
    logs_frame = frames[1]
    assert logs_frame.startswith("event: logs\n")
    payload = json.loads(logs_frame.split("data: ", 1)[1])
    assert [e["message"] for e in payload["logs"]] == ["m1", "m2"] and payload["missed"] == 1
    assert frames[2] == 'event: anomaly\ndata: {"id": "x"}\n\n'
    assert ": keepalive\n\n" in frames[3:]
    assert store.stream_count == 0  # finally içinde kapatıldı


async def test_ui_can_be_disabled() -> None:
    app = build_app(extra="ui:\n  enabled: false\n")
    assert app.activity is None
    async with await _client(app) as c:
        assert (await c.get("/ui/")).status_code == 404
        assert (await c.get("/api/overview")).status_code == 404
