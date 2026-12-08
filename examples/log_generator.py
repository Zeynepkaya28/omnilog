"""Örnek log üreticisi: normal trafik + anomali senaryosu.

    python examples/log_generator.py --url http://localhost:8080 --scenario both

Senaryolar:
* ``normal``: payment-api (JSON), legacy-billing (CSV) ve edge-routers (syslog UDP) için düşük oranlı,
  çoğunlukla INFO loglar. Bazı loglar maske testi için sahte kart/e-posta/parola içerir.
* ``anomaly``: payment-api'den kısa sürede yoğun ERROR patlaması (eşik + hacim artışı).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import socket
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

import httpx

TEST_CARD = "4111 1111 1111 1111"  # Luhn-geçerli test kartı (gerçek değil)
MESSAGES = [
    "payment authorized",
    "payment captured",
    "refund issued",
    "customer lookup ok",
    "3DS challenge completed",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normal_events(n: int, rng: random.Random | None = None) -> Iterator[dict[str, Any]]:
    r = rng or random.Random()
    for i in range(n):
        level = r.choices(["DEBUG", "INFO", "WARN", "ERROR"], weights=[20, 70, 8, 2])[0]
        event: dict[str, Any] = {
            "timestamp": _now(),
            "level": level,
            "message": r.choice(MESSAGES),
            "service": "payment-api",
            "trace_id": f"{r.getrandbits(64):016x}",
            "client_ip": f"10.0.{r.randint(0, 3)}.{r.randint(1, 254)}",
            "order_id": i,
        }
        if i % 25 == 0:
            event["message"] = f"card {TEST_CARD} charged for ali.veli@example.com password=hunter2"
        yield event


def anomaly_burst(n: int) -> Iterator[dict[str, Any]]:
    for i in range(n):
        yield {
            "timestamp": _now(),
            "level": "ERROR",
            "message": f"upstream bank timeout after 30000ms (card {TEST_CARD})",
            "service": "payment-api",
            "attempt": i,
        }


def csv_line(rng: random.Random) -> str:
    level = rng.choice(["INFO", "INFO", "WARN"])
    return f'{_now()},{level},billing,"invoice {rng.randint(1000, 9999)} generated"'


def syslog_line(rng: random.Random) -> str:
    sev = rng.choice([6, 6, 5, 4])
    return f"<{16 * 8 + sev}>1 {_now()} edge-{rng.randint(1, 3)} bgpd - - - neighbor 10.0.0.{rng.randint(1, 9)} keepalive"


async def post_batch(client: httpx.AsyncClient, url: str, source: str, events: list[dict[str, Any]]) -> int:
    body = "\n".join(json.dumps(e) for e in events)
    for _ in range(5):
        resp = await client.post(
            f"{url}/ingest", params={"source": source}, content=body,
            headers={"Content-Type": "application/x-ndjson"},
        )
        if resp.status_code != 429:
            resp.raise_for_status()
            return len(events)
        await asyncio.sleep(float(resp.headers.get("Retry-After", "1")))
    return 0


async def run(url: str, scenario: str, syslog_host: str, syslog_port: int, duration: float, rate: float) -> None:
    rng = random.Random(42)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    async with httpx.AsyncClient(timeout=10) as client:
        if scenario in ("normal", "both"):
            loop = asyncio.get_running_loop()
            end = loop.time() + duration
            sent = 0
            while loop.time() < end:
                sent += await post_batch(client, url, "payment-api", list(normal_events(int(rate), rng)))
                await client.post(f"{url}/ingest", params={"source": "legacy-billing"},
                                  content="\n".join(csv_line(rng) for _ in range(5)),
                                  headers={"Content-Type": "text/csv"})
                for _ in range(5):
                    sock.sendto(syslog_line(rng).encode(), (syslog_host, syslog_port))
                await asyncio.sleep(1)
            print(f"normal trafik: {sent} payment-api olayı gönderildi")
        if scenario in ("anomaly", "both"):
            sent = await post_batch(client, url, "payment-api", list(anomaly_burst(120)))
            print(f"anomali patlaması: {sent} ERROR gönderildi")
    sock.close()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--scenario", choices=["normal", "anomaly", "both"], default="both")
    p.add_argument("--syslog-host", default="localhost")
    p.add_argument("--syslog-port", type=int, default=5514)
    p.add_argument("--duration", type=float, default=30.0, help="normal trafik süresi (sn)")
    p.add_argument("--rate", type=float, default=20.0, help="saniyedeki payment-api olayı")
    a = p.parse_args()
    asyncio.run(run(a.url, a.scenario, a.syslog_host, a.syslog_port, a.duration, a.rate))


if __name__ == "__main__":
    main()
