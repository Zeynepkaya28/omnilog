"""Notifier sarmalayıcıları (Decorator).

Slack/e-posta/webhook sınıfları yalnızca *tek bir gönderim denemesi* yapar. Zaman aşımı, yeniden
deneme ve devre kesici, aynı ``Notifier`` arayüzünü uygulayan katmanlar olarak dışarıdan giydirilir:

    RetryingNotifier( CircuitBreakerNotifier( TimeoutNotifier( SlackNotifier ) ) )

Sıra bilinçlidir ve ``build_delivery_stack`` tarafından sabitlenir:

* Zaman aşımı en içte → takılan bir istek devre kesiciye *hata* olarak görünür.
* Devre kesici yeniden denemenin içinde → her deneme ayrı sayılır; devre açıldığı anda
  ``CircuitOpenError`` yeniden denenemez olduğu için kalan denemeler beklenmeden kesilir.
* Yeniden deneme en dışta → kanal kaç denemede düştüğünü ``DeliveryError.attempts`` ile bildirir.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass

from omnilog.core.interfaces import Notifier, NotifierError
from omnilog.core.models import AnomalyEvent

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 0.5
    max_delay: float = 30.0
    timeout: float = 10.0
    jitter: bool = True

    def backoff(self, attempt: int, rng: Callable[[], float] = random.random) -> float:
        delay: float = min(self.max_delay, self.base_delay * (2.0 ** (attempt - 1)))
        return delay * (0.5 + rng() / 2) if self.jitter else delay


class DeliveryError(Exception):
    """Son hata ve kaç denemede pes edildiği. ``__cause__`` asıl istisnadır."""

    def __init__(self, cause: BaseException, attempts: int) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.attempts = attempts


class NotifierDecorator(Notifier):
    """Tüm katmanların ortak tabanı: varsayılan olarak her şeyi sardığı nesneye devreder."""

    def __init__(self, inner: Notifier) -> None:
        self.inner = inner

    async def send(self, alert: AnomalyEvent) -> None:
        await self.inner.send(alert)

    async def aclose(self) -> None:
        await self.inner.aclose()


def layers(notifier: Notifier) -> Iterator[Notifier]:
    """Dıştan içe katmanları dolaşır; sonuncusu asıl kanaldır."""
    current: Notifier = notifier
    while isinstance(current, NotifierDecorator):
        yield current
        current = current.inner
    yield current


def innermost(notifier: Notifier) -> Notifier:
    *_, base = layers(notifier)
    return base


class TimeoutNotifier(NotifierDecorator):
    """Her denemeye üst süre koyar; aşılırsa ``TimeoutError`` (yeniden denenebilir)."""

    def __init__(self, inner: Notifier, timeout: float) -> None:
        super().__init__(inner)
        self.timeout = timeout

    async def send(self, alert: AnomalyEvent) -> None:
        await asyncio.wait_for(self.inner.send(alert), timeout=self.timeout)


class RetryingNotifier(NotifierDecorator):
    """Üstel geri çekilmeli yeniden deneme. Yeniden denenemez hatada hemen vazgeçer.

    Başarısızlıkta her zaman ``DeliveryError`` fırlatır; böylece çağıran taraf deneme sayısını bilir.
    """

    def __init__(
        self,
        inner: Notifier,
        policy: RetryPolicy,
        *,
        sleep: Sleep = asyncio.sleep,
        rng: Callable[[], float] = random.random,
        on_retry: Callable[[int, BaseException], None] | None = None,
    ) -> None:
        super().__init__(inner)
        self.policy = policy
        self._sleep = sleep
        self._rng = rng
        self._on_retry = on_retry
        self.last_attempts = 0  # son gönderimin kaç denemede bittiği (kanal başına tek worker çağırır)

    async def send(self, alert: AnomalyEvent) -> None:
        p = self.policy
        for attempt in range(1, p.max_attempts + 1):
            self.last_attempts = attempt
            try:
                await self.inner.send(alert)
                return
            except Exception as exc:
                if not is_retryable(exc) or attempt == p.max_attempts:
                    raise DeliveryError(exc, attempt) from exc
                if self._on_retry is not None:
                    self._on_retry(attempt, exc)
                await self._sleep(p.backoff(attempt, self._rng))


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, NotifierError):
        return exc.retryable
    return True  # zaman aşımı, ağ hataları, bilinmeyen hatalar
