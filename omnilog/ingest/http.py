"""HTTP ingest uçları (FastAPI).

``POST /ingest``: tekli JSON nesnesi, JSON dizisi, NDJSON ya da satır satır metin/CSV.
Kaynak ``?source=`` veya ``X-Source-Id`` başlığıyla belirtilir. Kuyrukta yer yoksa **429**
(``Retry-After``) döner ve tüm toplu istek reddedilir.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from omnilog import __version__
from omnilog.config.schema import SOURCE_ID_RE
from omnilog.ingest.service import RawRecord, is_reserved_source

if TYPE_CHECKING:
    from omnilog.app import OmniLogApp

LINE_TYPES = {
    "application/x-ndjson": "application/json",
    "application/jsonl": "application/json",
    "application/json-seq": "application/json",
    "text/csv": "text/csv",
    "application/csv": "text/csv",
    "text/plain": None,
}


def _error(status: int, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": message, **extra}, status_code=status)


def split_body(body: bytes, content_type: str) -> tuple[list[str], str | None]:
    """Gövdeyi kayıtlara böler; (kayıtlar, kayıt başına content-type ipucu) döner."""
    ctype = content_type.split(";", 1)[0].strip().lower()
    text = body.decode("utf-8", errors="replace").lstrip("﻿")
    if ctype == "application/json":
        data = json.loads(text)
        items = data if isinstance(data, list) else [data]
        return [json.dumps(i, ensure_ascii=False) if not isinstance(i, str) else i for i in items], "application/json"
    hint = LINE_TYPES.get(ctype)
    return [line for line in text.splitlines() if line.strip()], hint


def create_api(app: OmniLogApp) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await app.start()
        try:
            yield
        finally:
            await app.stop()

    api = FastAPI(title="OmniLog", version=__version__, lifespan=lifespan)
    cfg = app.config.ingest.http

    @api.post("/ingest", status_code=202)
    async def ingest(
        request: Request,
        source: str | None = Query(default=None),
        x_source_id: str | None = Header(default=None),
    ) -> JSONResponse:
        source_id = source or x_source_id or cfg.default_source
        if not SOURCE_ID_RE.match(source_id):
            return _error(400, "geçersiz kaynak id")
        if is_reserved_source(source_id):
            app.metrics.events_dropped.inc(reason="self_ingest")
            return _error(400, "'omnilog' önekli kaynaklar ayrılmıştır (öz-döngü koruması)")
        length = request.headers.get("content-length")
        if length is not None and length.isdigit() and int(length) > cfg.max_body_bytes:
            return _error(413, "gövde çok büyük")
        body = await request.body()
        if len(body) > cfg.max_body_bytes:
            return _error(413, "gövde çok büyük")
        try:
            records, hint = split_body(body, request.headers.get("content-type", "text/plain"))
        except (json.JSONDecodeError, RecursionError) as exc:
            return _error(400, f"geçersiz JSON: {exc}")
        if not records:
            return _error(400, "boş gövde")
        if len(records) > cfg.max_batch_records:
            return _error(413, f"toplu istek en fazla {cfg.max_batch_records} kayıt içerebilir")
        batch = [RawRecord(source_id, r, hint, "http") for r in records]
        if not app.ingest.try_submit_batch(batch):
            return JSONResponse(
                {"error": "kuyruk dolu", "dropped": len(batch)}, status_code=429, headers={"Retry-After": "1"}
            )
        return JSONResponse({"accepted": len(batch)}, status_code=202)

    @api.get("/health")
    async def health() -> JSONResponse:
        depth = app.ingest.queue.qsize()
        cap = app.ingest.capacity
        status = "degraded" if depth >= 0.9 * cap else "ok"
        return JSONResponse(
            {
                "status": status,
                "version": __version__,
                "uptime_seconds": round(app.uptime(), 3),
                "queue_depth": depth,
                "queue_capacity": cap,
                "dead_letters": len(app.dlq),
            }
        )

    @api.get("/metrics")
    async def metrics() -> PlainTextResponse:
        return PlainTextResponse(app.metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8")

    @api.get("/alerts/dead-letter")
    async def dead_letters(limit: int = Query(default=100, ge=1, le=1000)) -> JSONResponse:
        items = list(app.dlq.items)[-limit:]
        return JSONResponse({"count": len(app.dlq), "items": items})

    if app.activity is not None:
        from omnilog.ui import create_ui_router

        api.include_router(create_ui_router(app))
    return api
