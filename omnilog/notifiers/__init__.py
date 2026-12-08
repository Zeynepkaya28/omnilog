"""Uyarı kanalları (Observer) ve teslimat altyapısı."""

from omnilog.notifiers import email, slack, webhook  # noqa: F401  (kayıt yan etkisi)
from omnilog.notifiers.alerting import AlertManager
from omnilog.notifiers.base import NOTIFIERS, NotifierContext, register_notifier
from omnilog.notifiers.delivery import ChannelWorker, DeadLetterQueue, RetryPolicy, RoutedAlert

__all__ = [
    "NOTIFIERS",
    "AlertManager",
    "ChannelWorker",
    "DeadLetterQueue",
    "NotifierContext",
    "RetryPolicy",
    "RoutedAlert",
    "register_notifier",
]
