"""Örnek eklenti: Microsoft Teams kanalı (Incoming Webhook / Workflows, Adaptive Card).

Yapılandırma::

    plugins: [examples.plugins.teams_notifier]
    alerts:
      channels:
        teams: { webhook_url: ${TEAMS_WEBHOOK_URL} }
      routes:
        - { severity: CRITICAL, channels: [slack, teams] }
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, SecretStr

from omnilog.core.interfaces import Notifier
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers import NotifierContext, register_notifier
from omnilog.notifiers.base import raise_for_response
from omnilog.notifiers.formatting import samples_text, summary_lines, title


class TeamsOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    webhook_url: SecretStr


def adaptive_card(alert: AnomalyEvent) -> dict[str, Any]:
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "size": "Large", "weight": "Bolder", "text": title(alert),
         "color": "Attention" if alert.severity.value == "CRITICAL" else "Warning"},
        {"type": "TextBlock", "wrap": True, "text": "\n\n".join(summary_lines(alert))},
    ]
    if alert.samples:
        body.append({"type": "TextBlock", "wrap": True, "fontType": "Monospace", "text": samples_text(alert)})
    return {
        "type": "message",
        "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive",
            "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard", "version": "1.4", "body": body},
        }],
    }


class TeamsNotifier(Notifier):
    def __init__(self, options: TeamsOptions, ctx: NotifierContext) -> None:
        self._url = options.webhook_url
        self._http = ctx.http

    async def send(self, alert: AnomalyEvent) -> None:
        response = await self._http.post(self._url.get_secret_value(), json=adaptive_card(alert))
        raise_for_response(response, "teams")


@register_notifier("teams", "msteams")
def build_teams(options: Mapping[str, Any], ctx: NotifierContext) -> Notifier:
    return TeamsNotifier(TeamsOptions.model_validate(dict(options)), ctx)
