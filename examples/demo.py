"""Tek kapsayıcılık canlı demo: OmniLog + sahte uyarı alıcısı + kesintisiz örnek trafik.

    python -m examples.demo            # PORT ortam değişkeni yoksa 8080

Render, Railway gibi tek port açan barındırma servisleri için yazıldı:
* OmniLog dışarıya ``0.0.0.0:$PORT`` üzerinden açılır (panel ``/ui/``).
* Sahte Slack/webhook alıcısı yalnızca kapsayıcı içinde ``127.0.0.1:9000``'de dinler.
* Örnek log üreticisi sürekli normal trafik gönderir; birkaç dakikada bir ERROR patlaması
  yaparak anomali ve uyarı üretir.

Gerçek bir gizli değer kullanılmaz: webhook imza anahtarı her açılışta rastgele üretilir.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import sys
from pathlib import Path

import httpx
import uvicorn

RECEIVER_PORT = 9000
NORMAL_SECONDS = 240.0  # iki anomali patlaması arasındaki normal trafik süresi
FIRST_BURST_AFTER = 20.0  # yeni açılan demoda ilk anomali beklemeden görünsün
CONFIG = Path(os.environ.get("OMNILOG_DEMO_CONFIG", Path(__file__).resolve().parent.parent / "docker" / "demo.yaml"))

# Yapılandırma ${...} değerlerini ortamdan okur; demo bunları kendi içindeki alıcıya yönlendirir.
os.environ.setdefault("SLACK_WEBHOOK_URL", f"http://127.0.0.1:{RECEIVER_PORT}/slack")
os.environ.setdefault("ALERT_WEBHOOK_URL", f"http://127.0.0.1:{RECEIVER_PORT}/webhook")
os.environ.setdefault("WEBHOOK_SECRET", secrets.token_hex(24))

from examples.log_generator import run as generate  # noqa: E402
from examples.mock_receiver import app as receiver_app  # noqa: E402
from omnilog.app import OmniLogApp  # noqa: E402
from omnilog.config import load_config  # noqa: E402
from omnilog.ingest.http import create_api  # noqa: E402
from omnilog.observability.logging import setup_logging  # noqa: E402


async def wait_until_up(url: str, timeout: float = 60.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    async with httpx.AsyncClient(timeout=2) as client:
        while loop.time() < end:
            try:
                if (await client.get(url + "/health")).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    raise RuntimeError("OmniLog zamanında açılmadı")


async def traffic(url: str) -> None:
    """Normal trafik → kısa ERROR patlaması → tekrar; hata olursa biraz bekleyip sürdürür."""
    await wait_until_up(url)
    duration = FIRST_BURST_AFTER
    while True:
        try:
            await generate(url, "both", "127.0.0.1", 5514, duration, 20.0)
            duration = NORMAL_SECONDS
        except (httpx.HTTPError, OSError) as exc:
            print(f"demo trafiği durdu, yeniden deneniyor: {exc}", file=sys.stderr, flush=True)
            await asyncio.sleep(5)


async def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    config = load_config(str(CONFIG))
    setup_logging(config.logging.level)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # üreticinin her isteği loga düşmesin
    omnilog = uvicorn.Server(uvicorn.Config(create_api(OmniLogApp(config)), host="0.0.0.0", port=port, log_config=None, access_log=False))
    receiver = uvicorn.Server(uvicorn.Config(receiver_app, host="127.0.0.1", port=RECEIVER_PORT, log_level="warning", access_log=False))
    gen = asyncio.create_task(traffic(f"http://127.0.0.1:{port}"))
    try:
        await asyncio.gather(omnilog.serve(), receiver.serve())
    finally:
        gen.cancel()


if __name__ == "__main__":
    asyncio.run(main())
