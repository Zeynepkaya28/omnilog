from __future__ import annotations

import asyncio
import socket

from omnilog.app import OmniLogApp
from omnilog.core.bus import Topics
from omnilog.core.models import LogEvent, LogLevel
from tests.fixtures.sample_logs import SYSLOG_3164, SYSLOG_5424
from tests.integration.conftest import build_app

SYSLOG_CFG = "  syslog: { enabled: true, host: 127.0.0.1, udp_port: 0, tcp_port: 0 }\n"


async def wait_for(events: list[LogEvent], n: int, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while len(events) < n:
            await asyncio.sleep(0.01)


async def test_udp_and_tcp_syslog() -> None:
    app: OmniLogApp = build_app(extra=SYSLOG_CFG)
    events: list[LogEvent] = []

    async def on(e: LogEvent) -> None:
        events.append(e)

    app.bus.subscribe(Topics.LOG_PROCESSED, on)
    await app.start()
    try:
        assert app.syslog is not None and app.syslog.source_id == "edge-routers"
        udp = app.syslog.udp_address
        tcp = app.syslog.tcp_address
        assert udp and tcp
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(SYSLOG_5424.encode(), udp)
        await wait_for(events, 1)

        reader, writer = await asyncio.open_connection(*tcp)
        framed = SYSLOG_3164.encode()
        writer.write(f"{len(framed)} ".encode() + framed)  # octet-counting
        writer.write(b"<11>1 - host app - - - newline framed error\n")  # non-transparent
        await writer.drain()
        await wait_for(events, 3)
        writer.close()
        await writer.wait_closed()
    finally:
        await app.stop()
    assert events[0].attributes["host"] == "router1"
    assert events[1].level is LogLevel.FATAL and "su root" in events[1].message
    assert events[2].level is LogLevel.ERROR and events[2].source == "edge-routers"


async def test_tcp_oversized_frame_closes_connection() -> None:
    app = build_app(extra="  syslog: { enabled: true, host: 127.0.0.1, udp_port: null, tcp_port: 0, source_id: routers }\n")
    await app.start()
    try:
        assert app.syslog is not None and app.syslog.udp_address is None
        tcp = app.syslog.tcp_address
        assert tcp
        reader, writer = await asyncio.open_connection(*tcp)
        writer.write(b"99999999 xx")
        await writer.drain()
        assert await asyncio.wait_for(reader.read(), 2) == b""
        writer.close()
    finally:
        await app.stop()
