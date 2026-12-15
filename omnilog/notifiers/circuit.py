"""Kanal devre kesicisi (State deseni).

Bir kanal (ör. Slack) uzun süre çöktüğünde her uyarı için 5 deneme yapmak hem zaman kaybıdır hem
karşı tarafa yük bindirir. Devre kesici kanalın sağlığını üç durumla izler; her durum ayrı bir
sınıftır ve bir sonraki duruma geçişe kendisi karar verir:

    Kapalı ──(art arda N hata)──▶ Açık ──(bekleme süresi doldu)──▶ Yarı açık
       ▲                                                              │
       └──────────────(deneme başarılı)───────────────────────────────┤
                         Açık ◀──────(deneme başarısız)───────────────┘

* **Kapalı**: gönderimler geçer, art arda gelen hatalar sayılır.
* **Açık**: gönderim hiç denenmez, ``CircuitOpenError`` (yeniden denenemez) → uyarı doğrudan DLQ'ya.
* **Yarı açık**: tek bir deneme gönderimine izin verilir; sonucu devreyi kapatır ya da yeniden açar.

Yalnızca *yeniden denenebilir* hatalar (zaman aşımı, ağ, 429/5xx) sayılır. HTTP 400 gibi hatalar
kanalın ayakta olduğunu ama isteğin hatalı olduğunu gösterir; devreyi açmaz.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar

from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.models import AnomalyEvent
from omnilog.notifiers.decorators import NotifierDecorator, is_retryable


class CircuitOpenError(NotifierError):
    def __init__(self, channel: str, retry_in: float) -> None:
        super().__init__(f"devre açık: {channel} kanalı {retry_in:.0f} sn sonra yeniden denenecek", retryable=False)
        self.retry_in = retry_in


@dataclass(frozen=True)
class BreakerSettings:
    failure_threshold: int = 5
    reset_seconds: float = 60.0


class CircuitState(ABC):
    """Durum arayüzü. Somut durumlar geçişleri ``breaker.transition`` ile yapar."""

    name: ClassVar[str]

    @abstractmethod
    def before_send(self, breaker: CircuitBreakerNotifier) -> None:
        """Gönderime izin verilmiyorsa ``CircuitOpenError`` fırlatır."""

    @abstractmethod
    def on_success(self, breaker: CircuitBreakerNotifier) -> None: ...

    @abstractmethod
    def on_failure(self, breaker: CircuitBreakerNotifier) -> None: ...


class ClosedState(CircuitState):
    name = "closed"

    def __init__(self) -> None:
        self.failures = 0

    def before_send(self, breaker: CircuitBreakerNotifier) -> None:
        return None

    def on_success(self, breaker: CircuitBreakerNotifier) -> None:
        self.failures = 0

    def on_failure(self, breaker: CircuitBreakerNotifier) -> None:
        self.failures += 1
        if self.failures >= breaker.settings.failure_threshold:
            breaker.transition(OpenState(breaker.clock()))


class OpenState(CircuitState):
    name = "open"

    def __init__(self, opened_at: float) -> None:
        self.opened_at = opened_at

    def retry_in(self, breaker: CircuitBreakerNotifier) -> float:
        return max(0.0, self.opened_at + breaker.settings.reset_seconds - breaker.clock())

    def before_send(self, breaker: CircuitBreakerNotifier) -> None:
        remaining = self.retry_in(breaker)
        if remaining > 0:
            raise CircuitOpenError(breaker.channel, remaining)
        half_open = HalfOpenState()
        breaker.transition(half_open)
        half_open.before_send(breaker)  # bu gönderim deneme gönderimidir

    # Açıkken gönderim yapılmadığı için bu iki olay normalde gelmez.
    def on_success(self, breaker: CircuitBreakerNotifier) -> None:  # pragma: no cover
        return None

    def on_failure(self, breaker: CircuitBreakerNotifier) -> None:  # pragma: no cover
        return None


class HalfOpenState(CircuitState):
    name = "half_open"

    def __init__(self) -> None:
        self.trial_in_flight = False

    def before_send(self, breaker: CircuitBreakerNotifier) -> None:
        if self.trial_in_flight:
            raise CircuitOpenError(breaker.channel, 0.0)
        self.trial_in_flight = True

    def on_success(self, breaker: CircuitBreakerNotifier) -> None:
        breaker.transition(ClosedState())

    def on_failure(self, breaker: CircuitBreakerNotifier) -> None:
        breaker.transition(OpenState(breaker.clock()))


Listener = Callable[[str, str, str], None]  # (kanal, eski durum, yeni durum)


class CircuitBreakerNotifier(NotifierDecorator):
    """Durumu tutan bağlam (Context). Gönderimi durum nesnesine danışarak yapar."""

    def __init__(
        self,
        inner: Notifier,
        channel: str,
        settings: BreakerSettings | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_transition: Listener | None = None,
    ) -> None:
        super().__init__(inner)
        self.channel = channel
        self.settings = settings or BreakerSettings()
        self.clock = clock
        self._on_transition = on_transition
        self.state: CircuitState = ClosedState()

    def transition(self, new: CircuitState) -> None:
        old, self.state = self.state, new
        if self._on_transition is not None and old.name != new.name:
            self._on_transition(self.channel, old.name, new.name)

    def snapshot(self) -> dict[str, object]:
        """Panel için okunabilir durum özeti."""
        state = self.state
        info: dict[str, object] = {"state": state.name, "failure_threshold": self.settings.failure_threshold}
        if isinstance(state, ClosedState):
            info["failures"] = state.failures
        elif isinstance(state, OpenState):
            info["retry_in"] = round(state.retry_in(self), 1)
        return info

    async def send(self, alert: AnomalyEvent) -> None:
        self.state.before_send(self)
        state = self.state
        try:
            await self.inner.send(alert)
        except Exception as exc:
            if self.state is state:  # beklerken başka bir gönderim durumu değiştirdiyse eskisini yok say
                if is_retryable(exc):
                    state.on_failure(self)
                elif isinstance(state, HalfOpenState):
                    state.on_success(self)  # kanal yanıt verdi; istek hatalı olsa da ayakta
            raise
        if self.state is state:
            state.on_success(self)
