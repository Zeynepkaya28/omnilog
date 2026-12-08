"""SlackNotifier: Incoming Webhook'a Block Kit mesajı gönderir."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, SecretStr

from omnilog.core.interfaces import Notifier
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers.base import NotifierContext, raise_for_response, register_notifier
from omnilog.notifiers.formatting import SEVERITY_EMOJI, samples_text, title


class SlackOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    webhook_url: SecretStr
    channel: str | None = None
    username: str = "OmniLog"


def build_blocks(alert: AnomalyEvent) -> dict[str, Any]:
    emoji = SEVERITY_EMOJI.get(alert.severity.value, "")
    fields = [
        {"type": "mrkdwn", "text": f"*Kaynak:*\n{alert.source}"},
        {"type": "mrkdwn", "text": f"*Önem:*\n{alert.severity.value}"},
        {"type": "mrkdwn", "text": f"*Gözlenen:*\n{alert.observed:g}"},
        {"type": "mrkdwn", "text": f"*Eşik:*\n{alert.threshold:g}"},
    ]
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": f"{emoji} {title(alert)}"[:150], "emoji": True}},
        {"type": "section", "fields": fields},
    ]
    if alert.description:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": alert.description[:2900]}})
    if alert.samples:
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*Örnek loglar:*\n```{samples_text(alert, 2800)}```"}}
        )
    context = f"{alert.window_start:%H:%M:%S} → {alert.window_end:%H:%M:%S} UTC · id `{alert.id}`"
    if alert.suppressed_count:
        context += f" · {alert.suppressed_count} tekrar susturuldu"
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": context}]})
    return {"text": title(alert), "blocks": blocks}


class SlackNotifier(Notifier):
    def __init__(self, options: SlackOptions, ctx: NotifierContext) -> None:
        self.options = options
        self._http = ctx.http

    async def send(self, alert: AnomalyEvent) -> None:
        payload = build_blocks(alert)
        payload["username"] = self.options.username
        if self.options.channel:
            payload["channel"] = self.options.channel
        response = await self._http.post(self.options.webhook_url.get_secret_value(), json=payload)
        raise_for_response(response, "slack")


@register_notifier("slack")
def build_slack(options: Mapping[str, Any], ctx: NotifierContext) -> Notifier:
    return SlackNotifier(SlackOptions.model_validate(dict(options)), ctx)
