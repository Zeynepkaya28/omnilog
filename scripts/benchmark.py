"""Basit throughput benchmark'ı: parse + tam pipeline (filter, mask, enrich, anomaly), tek çekirdek.

    python scripts/benchmark.py --events 50000

Ölçüm HTTP katmanını dışarıda bırakır; ingest kuyruğu + worker yolunu (``IngestService.process``)
doğrudan sürer. Hedef: ≥ 5.000 olay/sn.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import time

from omnilog.app import OmniLogApp
from omnilog.config import load_config_text
from omnilog.ingest.service import RawRecord

CONFIG = """
sources:
  - id: payment-api
    format: json
  - id: legacy-billing
    format: csv
    csv_columns: [timestamp, level, service, message]
  - id: edge-routers
    format: syslog
pipeline:
  - filter: { min_level: INFO, sample: { DEBUG: 0.1 } }
  - mask: { rules: [password, token, credit_card, email, tckn, iban], mode: partial }
  - enrich: { environment: prod }
  - anomaly:
      detectors:
        - threshold: { level: ERROR, count: 50, window_seconds: 60 }
        - rate_spike: { sigma: 3, window_seconds: 60, history: 30 }
ingest:
  queue_size: 100000
"""


def make_records(n: int, seed: int = 7) -> list[RawRecord]:
    rng = random.Random(seed)
    out: list[RawRecord] = []
    for i in range(n):
        kind = i % 10
        if kind < 7:
            level = rng.choices(["DEBUG", "INFO", "WARN", "ERROR"], weights=[10, 80, 8, 2])[0]
            msg = "payment authorized for order %d" % i
            if i % 20 == 0:
                msg = "card 4111 1111 1111 1111 charged for ali.veli@example.com password=hunter2"
            raw = json.dumps({
                "timestamp": "2026-01-01T10:00:00Z", "level": level, "message": msg,
                "service": "payment-api", "trace_id": "%016x" % rng.getrandbits(64),
                "client_ip": "10.0.0.%d" % rng.randint(1, 254), "user": {"id": i, "email": "u%d@example.com" % i},
            })
            out.append(RawRecord("payment-api", raw))
        elif kind < 9:
            out.append(RawRecord("legacy-billing", '2026-01-01T10:00:00Z,INFO,billing,"invoice %d generated"' % i))
        else:
            out.append(RawRecord("edge-routers", "<134>1 2026-01-01T10:00:00Z edge-1 bgpd - - - neighbor up %d" % i))
    return out


async def run(n: int) -> float:
    app = OmniLogApp(load_config_text(CONFIG, env={}))
    records = make_records(n)
    # Isınma
    for rec in records[:500]:
        await app.ingest.process(rec)
    start = time.perf_counter()
    for rec in records:
        await app.ingest.process(rec)
    elapsed = time.perf_counter() - start
    await app.stop()
    rate = n / elapsed
    print(f"{n} olay {elapsed:.2f} sn'de işlendi -> {rate:,.0f} olay/sn")
    processed = sum(app.metrics.events_processed.values.values())
    anomalies = sum(app.metrics.anomalies.values.values())
    print(f"pipeline'ı tamamlayan: {processed:.0f}, anomali: {anomalies:.0f}")
    return rate


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--events", type=int, default=50_000)
    p.add_argument("--target", type=float, default=5_000)
    a = p.parse_args()
    rate = asyncio.run(run(a.events))
    status = "BAŞARILI" if rate >= a.target else "HEDEFİN ALTINDA"
    print(f"hedef {a.target:,.0f} olay/sn: {status}")
    raise SystemExit(0 if rate >= a.target else 1)


if __name__ == "__main__":
    main()
