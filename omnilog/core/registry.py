"""Genel amaçlı isim → nesne kaydı.

Factory'ler (parser, processor, dedektör, notifier) somut sınıfları import etmez; bunun yerine bu
kayıtlara bakar. Yeni bir eklenti yalnızca kendi modülünde ``@register_...("ad")`` dekoratörünü
kullanır ve ``plugins:`` listesine eklenir — çekirdek kod değişmez (Open/Closed).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Generic, TypeVar

T = TypeVar("T")


class Registry(Generic[T]):
    def __init__(self, kind: str) -> None:
        self._kind = kind
        self._items: dict[str, T] = {}
        self._canonical: dict[str, str] = {}

    def register(self, name: str, *aliases: str) -> Callable[[T], T]:
        def decorator(item: T) -> T:
            self.add(name, item, *aliases)
            return item

        return decorator

    def add(self, name: str, item: T, *aliases: str) -> None:
        for key in (name, *aliases):
            norm = key.strip().lower()
            existing = self._items.get(norm)
            if existing is not None and existing is not item:
                raise ValueError(f"{self._kind} '{key}' zaten kayıtlı")
            self._items[norm] = item
            self._canonical[norm] = name.strip().lower()

    def get(self, name: str) -> T:
        try:
            return self._items[name.strip().lower()]
        except KeyError:
            raise KeyError(
                f"bilinmeyen {self._kind}: '{name}'. Kayıtlı olanlar: {', '.join(self.names())}"
            ) from None

    def canonical(self, name: str) -> str:
        return self._canonical[name.strip().lower()]

    def names(self) -> list[str]:
        return sorted(set(self._canonical.values()))

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name.strip().lower() in self._items

    def __iter__(self) -> Iterator[tuple[str, T]]:
        for name in self.names():
            yield name, self._items[name]
