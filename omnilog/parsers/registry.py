"""Parser kaydı. ``@register_parser("logfmt")`` ile yeni format factory'ye dokunmadan eklenir."""

from __future__ import annotations

from collections.abc import Callable

from omnilog.core.registry import Registry
from omnilog.parsers.base import LogParser

PARSERS: Registry[type[LogParser]] = Registry("parser")


def register_parser(name: str, *aliases: str) -> Callable[[type[LogParser]], type[LogParser]]:
    def decorator(cls: type[LogParser]) -> type[LogParser]:
        cls.format_name = name
        PARSERS.add(name, cls, *aliases)
        return cls

    return decorator
