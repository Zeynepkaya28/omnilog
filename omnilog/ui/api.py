"""Panel API'si.

Tüm uçlar salt okunurdur ve yalnızca pipeline'dan çıkmış (maskelenmiş) veriyi döner.
Yapılandırma görünümünde gizli alanlar karartılır, URL'lerin yalnızca şema+host kısmı gösterilir.
Panelde kimlik doğrulama yoktur: portu görebilen herkes okuyabilir. Servisi dışarıya açıyorsanız
paneli ``ui.enabled: false`` ile kapatın ya da önüne kimlik doğrulayan bir ters vekil koyun.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse

from omnilog import __version__
from omnilog.config.loader import SECRET_KEYS
from omnilog.core.models import LogEvent, LogLevel
from omnilog.observability.activity import ActivityStore, StreamClient

if TYPE_CHECKING:
    from omnilog.app import OmniLogApp

STATIC_DIR = Path(__file__).parent / "static"
# Panelin sayfaları: /ui/<ad> → static/<dosya>. Her modül kendi sayfasıdır.
PAGES = {
    "": "home.html",
    "overview": "overview.html",
    "logs": "logs.html",
    "anomalies": "anomalies.html",
    "config": "config.html",
}
REDACTED = "••••••"
URL_KEYS = frozenset({"url", "endpoint"})
MAX_TEXT = 4000
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def log_to_dict(event: LogEvent) -> dict[str, Any]:
    data = event.to_dict()
    data["message"] = event.message[:MAX_TEXT]
    data["raw"] = event.raw[:MAX_TEXT]
    data["level_value"] = int(event.level)
    return data


def redact_config(node: Any, key: str | None = None) -> Any:
    if isinstance(node, dict):
        return {k: redact_config(v, str(k)) for k, v in node.items()}
    if isinstance(node, list):
        return [redact_config(v) for v in node]
    lowered = (key or "").lower()
    if node is None or node == "":
        return node
    if lowered in SECRET_KEYS or lowered in {"username", "hash_salt_env"}:
        return REDACTED
    if lowered in URL_KEYS and isinstance(node, str):
        parts = urlsplit(node)
        return f"{parts.scheme}://{parts.hostname}/…" if parts.scheme and parts.hostname else REDACTED
    return node


async def event_stream(
    store: ActivityStore,
    client: StreamClient,
    is_disconnected: Callable[[], Awaitable[bool]],
    *,
    batch_interval: float = 0.5,
    heartbeat: float = 15.0,
    max_batch: int = 200,
) -> AsyncIterator[str]:
    """SSE çerçeveleri üretir. Loglar ``batch_interval`` aralıklarla toplu gönderilir; tarayıcı
    saniyede binlerce olayla boğulmaz. Kaçırılan olay sayısı ``missed`` alanıyla bildirilir."""
    try:
        # Vekil sunucular (ör. Netlify) küçük ilk parçayı tamponda bekletebilir; 2 KB yorum satırı
        # akışı hemen açar, böylece panel "Canlı" durumuna gecikmeden geçer.
        yield "retry: 3000\n\n:" + " " * 2048 + "\n\n"
        while not await is_disconnected():
            try:
                await asyncio.wait_for(client.wakeup.wait(), timeout=heartbeat)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            await asyncio.sleep(batch_interval)
            logs, updates, missed = client.drain()
            if logs:
                extra = max(0, len(logs) - max_batch)
                payload = {"logs": [log_to_dict(e) for e in logs[-max_batch:]], "missed": missed + extra}
                yield f"event: logs\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
            for update in updates:
                yield f"event: {update['type']}\ndata: {json.dumps(update['data'], ensure_ascii=False, default=str)}\n\n"
    finally:
        store.close_stream(client)


def create_ui_router(app: OmniLogApp) -> APIRouter:
    store = app.activity
    if store is None:  # pragma: no cover - yalnızca ui.enabled iken çağrılır
        raise RuntimeError("panel kapalı")
    router = APIRouter()
    api = APIRouter(prefix="/api")

    @router.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/ui/")

    @router.get("/ui", include_in_schema=False)
    async def ui_redirect() -> RedirectResponse:
        return RedirectResponse("/ui/")

    @router.get("/ui/", include_in_schema=False)
    async def home() -> FileResponse:
        return FileResponse(STATIC_DIR / PAGES[""], headers={**SECURITY_HEADERS, "Cache-Control": "no-cache"})

    @router.get("/ui/{page}", include_in_schema=False)
    async def page(page: str) -> FileResponse:
        filename = PAGES.get(page)
        if not filename:
            raise HTTPException(status_code=404)
        return FileResponse(STATIC_DIR / filename, headers={**SECURITY_HEADERS, "Cache-Control": "no-cache"})

    @router.get("/ui/static/{name}", include_in_schema=False)
    async def static(name: str) -> FileResponse:
        path = (STATIC_DIR / name).resolve()
        if path.parent != STATIC_DIR.resolve() or not path.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(path, headers={**SECURITY_HEADERS, "Cache-Control": "no-cache"})

    @api.get("/session")
    async def session() -> JSONResponse:
        return JSONResponse({"version": __version__})

    @api.get("/overview")
    async def overview() -> JSONResponse:
        m = app.metrics
        depth = app.ingest.queue.qsize()
        cap = app.ingest.capacity
        sources = sorted(m.events_processed.by_label("source").items(), key=lambda kv: kv[1], reverse=True)
        alerts = m.alerts.by_label("status")
        return JSONResponse(
            {
                "status": "degraded" if depth >= 0.9 * cap else "ok",
                "version": __version__,
                "uptime_seconds": round(app.uptime(), 1),
                "rate_now": round(store.current_rate(), 2),
                "queue": {"depth": depth, "capacity": cap},
                "dead_letters": len(app.dlq),
                "channels": {name: w.status() for name, w in app.channels.items()},
                "streams": store.stream_count,
                "totals": {
                    "received": m.events_received.total(),
                    "processed": m.events_processed.total(),
                    "dropped": m.events_dropped.total(),
                    "parse_errors": m.parse_errors.total(),
                    "processing_errors": m.processing_errors.total(),
                    "anomalies": m.anomalies.total(),
                    "alerts_sent": alerts.get("sent", 0.0),
                    "alerts_failed": alerts.get("failed", 0.0),
                    "alerts_suppressed": m.alerts_suppressed.total(),
                },
                "dropped_by_reason": m.events_dropped.by_label("reason"),
                "sources": [{"source": s, "processed": v} for s, v in sources[:12]],
                "levels": {lvl.name: store.levels.get(lvl.name, 0) for lvl in LogLevel},
                "series": list(store.series),
            }
        )

    @api.get("/logs")
    async def logs(
        source: str | None = Query(default=None, max_length=128),
        min_level: str | None = Query(default=None, max_length=16),
        q: str | None = Query(default=None, max_length=200),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> JSONResponse:
        level: int | None = None
        if min_level:
            try:
                level = int(LogLevel.parse(min_level))
            except ValueError:
                raise HTTPException(status_code=400, detail="geçersiz seviye") from None
        found = store.query_logs(source=source or None, min_level=level, text=q or None, limit=limit)
        return JSONResponse({"items": [log_to_dict(e) for e in found], "sources": store.sources()})

    @api.get("/anomalies")
    async def anomalies(limit: int = Query(default=100, ge=1, le=500)) -> JSONResponse:
        return JSONResponse(
            {
                "items": store.anomaly_list(limit),
                "suppressed_total": store.suppressed_total,
                "dead_letters": list(app.dlq.items)[-100:][::-1],
            }
        )

    @api.get("/config")
    async def config() -> JSONResponse:
        data = app.config.model_dump(mode="json")
        data.pop("ui", None)
        return JSONResponse(
            {
                "config": redact_config(data),
                "channels": {name: w.status() for name, w in app.channels.items()},
            }
        )

    @api.get("/stream")
    async def stream(request: Request, logs: bool = Query(default=True)) -> StreamingResponse:
        # Log tablosu olmayan sayfalar yalnızca anomali güncellemelerini ister (logs=false).
        client = store.open_stream(include_logs=logs)
        return StreamingResponse(
            event_stream(store, client, request.is_disconnected),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    router.include_router(api)
    return router
