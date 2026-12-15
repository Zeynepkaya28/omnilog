"""Uyarı kanalları (Observer) ve teslimat altyapısı."""

from omnilog.notifiers import email, slack, webhook  # noqa: F401  (kayıt yan etkisi)
from omnilog.notifiers.alerting import AlertManager
from omnilog.notifiers.base import NOTIFIERS, NotifierContext, register_notifier
from omnilog.notifiers.circuit import BreakerSettings, CircuitBreakerNotifier, CircuitOpenError
from omnilog.notifiers.decorators import DeliveryError, RetryingNotifier, RetryPolicy, TimeoutNotifier
from omnilog.notifiers.delivery import ChannelWorker, DeadLetterQueue, RoutedAlert, build_delivery_stack

__all__ = [
    "NOTIFIERS",
    "AlertManager",
    "BreakerSettings",
    "CircuitBreakerNotifier",
    "CircuitOpenError",
    "DeliveryError",
    "RetryingNotifier",
    "TimeoutNotifier",
    "build_delivery_stack",
    "ChannelWorker",
    "DeadLetterQueue",
    "NotifierContext",
    "RetryPolicy",
    "RoutedAlert",
    "register_notifier",
]
