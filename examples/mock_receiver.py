"""Docker demo için sahte alıcı: Slack/Teams ve imzalı webhook isteklerini doğrular ve loglar.

    uvicorn examples.mock_receiver:app --port 9000
"""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from omnilog.notifiers.webhook import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify_signature

app = FastAPI(title="OmniLog mock receiver")
RECEIVED: list[dict[str, Any]] = []


@app.post("/slack")
async def slack(request: Request) -> JSONResponse:
    payload = await request.json()
    RECEIVED.append({"channel": "slack", "payload": payload})
    print(json.dumps({"receiver": "slack", "text": payload.get("text")}, ensure_ascii=False), flush=True)
    return JSONResponse({"ok": True})


@app.post("/webhook")
async def webhook(request: Request) -> JSONResponse:
    body = await request.body()
    secret = os.environ.get("WEBHOOK_SECRET", "")
    ok = verify_signature(
        secret, body, request.headers.get(TIMESTAMP_HEADER, ""), request.headers.get(SIGNATURE_HEADER, "")
    )
    RECEIVED.append({"channel": "webhook", "verified": ok, "payload": json.loads(body)})
    print(json.dumps({"receiver": "webhook", "signature_valid": ok}), flush=True)
    return JSONResponse({"verified": ok}, status_code=200 if ok else 401)


@app.get("/received")
async def received() -> JSONResponse:
    return JSONResponse(RECEIVED)
