"""Notifier kaydı ve kurulum bağlamı. Yeni kanal: ``@register_notifier("teams")``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.registry import Registry


@dataclass
class NotifierContext:
    http: httpx.AsyncClient
    timeout_seconds: float = 10.0


class NotifierFactory(Protocol):
    def __call__(self, options: Mapping[str, Any], ctx: NotifierContext) -> Notifier: ...


NOTIFIERS: Registry[NotifierFactory] = Registry("notifier")


def register_notifier(name: str, *aliases: str) -> Callable[[NotifierFactory], NotifierFactory]:
    return NOTIFIERS.register(name, *aliases)


def raise_for_response(response: httpx.Response, channel: str) -> None:
    """2xx dışı yanıtları sınıflandırır: 429 ve 5xx yeniden denenir, diğer 4xx denenmez."""
    if response.is_success:
        return
    retryable = response.status_code == 429 or response.status_code >= 500
    raise NotifierError(f"{channel} HTTP {response.status_code}: {response.text[:200]}", retryable=retryable)
