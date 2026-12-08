from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from omnilog.app import OmniLogApp
from omnilog.config import load_config_text
from omnilog.ingest.http import create_api

BASE_CONFIG = """
sources:
  - id: payment-api
    format: json
  - id: legacy-billing
    format: csv
    csv_columns: [timestamp, level, service, message]
  - id: edge-routers
    format: syslog
pipeline:
  - filter: { min_level: INFO }
  - mask: { rules: [password, token, credit_card, email, tckn, iban], mode: partial }
  - enrich: { environment: test }
  - anomaly:
      detectors:
        - threshold: { level: ERROR, count: 5, window_seconds: 60 }
ingest:
  queue_size: {queue_size}
"""


def build_app(queue_size: int = 1000, extra: str = "", **kwargs: Any) -> OmniLogApp:
    cfg = load_config_text(BASE_CONFIG.replace("{queue_size}", str(queue_size)) + extra, env={})
    return OmniLogApp(cfg, **kwargs)


@pytest.fixture
async def app() -> AsyncIterator[OmniLogApp]:
    a = build_app()
    await a.start()
    yield a
    await a.stop()


@pytest.fixture
async def client(app: OmniLogApp) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_api(app))
    async with httpx.AsyncClient(transport=transport, base_url="http://omnilog") as c:
        yield c
