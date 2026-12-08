"""EmailNotifier: aiosmtplib ile SMTP üzerinden düz metin e-posta."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from email.message import EmailMessage
from typing import Any

import aiosmtplib
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers.base import NotifierContext, register_notifier
from omnilog.notifiers.formatting import samples_json, summary_lines, title

SendFunc = Callable[..., Awaitable[Any]]


class EmailOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    smtp_host: str
    smtp_port: int = 587
    username: str | None = None
    password: SecretStr | None = None
    from_addr: str = "omnilog@localhost"
    to: list[str] = Field(min_length=1)
    starttls: bool = False
    use_tls: bool = False
    subject_prefix: str = "[OmniLog]"


def build_message(alert: AnomalyEvent, options: EmailOptions) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"{options.subject_prefix}{title(alert)}"
    msg["From"] = options.from_addr
    msg["To"] = ", ".join(options.to)
    body = "\n".join(summary_lines(alert))
    if alert.samples:
        body += "\n\nÖrnek loglar (maskelenmiş):\n" + samples_json(alert)
    msg.set_content(body)
    return msg


class EmailNotifier(Notifier):
    def __init__(self, options: EmailOptions, ctx: NotifierContext, send_func: SendFunc = aiosmtplib.send) -> None:
        self.options = options
        self._timeout = ctx.timeout_seconds
        self._send = send_func

    async def send(self, alert: AnomalyEvent) -> None:
        o = self.options
        try:
            await self._send(
                build_message(alert, o),
                hostname=o.smtp_host,
                port=o.smtp_port,
                username=o.username,
                password=o.password.get_secret_value() if o.password else None,
                start_tls=o.starttls,
                use_tls=o.use_tls,
                timeout=self._timeout,
            )
        except aiosmtplib.SMTPRecipientsRefused as exc:
            raise NotifierError(f"alıcılar reddedildi: {exc}", retryable=False) from exc
        except aiosmtplib.SMTPAuthenticationError as exc:
            raise NotifierError(f"SMTP kimlik doğrulama hatası: {exc}", retryable=False) from exc


@register_notifier("email", "smtp")
def build_email(options: Mapping[str, Any], ctx: NotifierContext) -> Notifier:
    return EmailNotifier(EmailOptions.model_validate(dict(options)), ctx)
