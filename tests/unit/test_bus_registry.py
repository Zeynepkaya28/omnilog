from __future__ import annotations

import pytest

from omnilog.core.bus import EventBus
from omnilog.core.registry import Registry


async def test_publish_isolates_failing_subscriber() -> None:
    bus = EventBus()
    received: list[str] = []

    async def bad(_: object) -> None:
        raise RuntimeError("boom")

    async def good(event: object) -> None:
        received.append(str(event))

    bus.subscribe("t", bad)
    bus.subscribe("t", good)
    await bus.publish("t", "x")
    assert received == ["x"]
    assert bus.handler_errors == 1


async def test_single_subscriber_failure_is_contained() -> None:
    bus = EventBus()

    async def bad(_: object) -> None:
        raise RuntimeError("boom")

    bus.subscribe("t", bad)
    await bus.publish("t", 1)
    assert bus.handler_errors == 1


async def test_unsubscribe_and_no_subscribers() -> None:
    bus = EventBus()
    seen: list[object] = []

    async def h(e: object) -> None:
        seen.append(e)

    unsub = bus.subscribe("t", h)
    assert bus.has_subscribers("t")
    unsub()
    unsub()  # idempotent
    await bus.publish("t", 1)
    await bus.publish("nobody", 1)
    assert seen == [] and not bus.has_subscribers("t")


def test_registry_register_get_aliases() -> None:
    reg: Registry[int] = Registry("thing")
    reg.add("One", 1, "uno")
    assert reg.get("one") == 1 and reg.get("UNO") == 1
    assert reg.canonical("uno") == "one"
    assert "one" in reg and 5 not in reg
    assert reg.names() == ["one"]
    assert list(reg) == [("one", 1)]
    with pytest.raises(KeyError, match="bilinmeyen thing"):
        reg.get("two")
    with pytest.raises(ValueError):
        reg.add("one", 2)

    @reg.register("deco")
    def _f() -> None: ...

    assert "deco" in reg
