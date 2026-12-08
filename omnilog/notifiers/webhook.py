"""WebhookNotifier: HMAC-SHA256 imzalı JSON POST.

İmza: ``X-OmniLog-Signature: sha256=hex(HMAC(secret, "<timestamp>." + body))`` ve
``X-OmniLog-Timestamp``. Zaman damgası imzaya dahil edildiği için yeniden oynatma saldırısı
alıcı tarafında ``verify_signature(..., tolerance_seconds=300)`` ile engellenir.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from omnilog.core.interfaces import Notifier
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers.base import NotifierContext, raise_for_response, register_notifier

SIGNATURE_HEADER = "X-OmniLog-Signature"
TIMESTAMP_HEADER = "X-OmniLog-Timestamp"
EVENT_ID_HEADER = "X-OmniLog-Event-Id"


class WebhookOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    secret: SecretStr
    headers: dict[str, str] = Field(default_factory=dict)


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify_signature(
    secret: str,
    body: bytes,
    timestamp: str,
    signature: str,
    *,
    tolerance_seconds: float = 300,
    now: float | None = None,
) -> bool:
    try:
        ts = float(timestamp)
    except ValueError:
        return False
    current = time.time() if now is None else now
    if abs(current - ts) > tolerance_seconds:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


class WebhookNotifier(Notifier):
    def __init__(self, options: WebhookOptions, ctx: NotifierContext, clock: Callable[[], float] = time.time) -> None:
        self.options = options
        self._http = ctx.http
        self._clock = clock

    def build_request(self, alert: AnomalyEvent) -> tuple[bytes, dict[str, str]]:
        payload: dict[str, Any] = {"type": "anomaly", "version": 1, "anomaly": alert.to_dict()}
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        timestamp = str(int(self._clock()))
        headers = {
            **self.options.headers,
            "Content-Type": "application/json",
            TIMESTAMP_HEADER: timestamp,
            SIGNATURE_HEADER: sign(self.options.secret.get_secret_value(), timestamp, body),
            EVENT_ID_HEADER: str(alert.id),
        }
        return body, headers

    async def send(self, alert: AnomalyEvent) -> None:
        body, headers = self.build_request(alert)
        response = await self._http.post(self.options.url, content=body, headers=headers)
        raise_for_response(response, "webhook")


@register_notifier("webhook")
def build_webhook(options: Mapping[str, Any], ctx: NotifierContext) -> Notifier:
    return WebhookNotifier(WebhookOptions.model_validate(dict(options)), ctx)
