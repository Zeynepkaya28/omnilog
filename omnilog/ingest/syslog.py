"""Syslog dinleyicisi (UDP ve TCP, varsayılan 5514).

TCP çerçeveleme RFC 6587: satır başı rakamla başlıyorsa *octet-counting* (``<uzunluk> <mesaj>``),
aksi halde satır sonu ile ayrılmış (*non-transparent framing*). UDP'de kuyruk doluysa paket düşer
(metrik); TCP'de okuma durur ve backpressure gönderene yansır.
"""

from __future__ import annotations

import asyncio
import logging

from omnilog.ingest.service import IngestService, RawRecord

logger = logging.getLogger("omnilog.ingest.syslog")
MAX_FRAME = 64 * 1024


class _UDPProtocol(asyncio.DatagramProtocol):
    def __init__(self, service: IngestService, source_id: str) -> None:
        self._service = service
        self._source = source_id

    def datagram_received(self, data: bytes, addr: tuple[str | object, int]) -> None:
        for line in data.splitlines():
            if line.strip():
                self._service.try_submit(RawRecord(self._source, line, None, "syslog"))


class SyslogServer:
    def __init__(
        self,
        service: IngestService,
        *,
        host: str = "0.0.0.0",
        udp_port: int | None = 5514,
        tcp_port: int | None = 5514,
        source_id: str = "syslog",
    ) -> None:
        self._service = service
        self._host = host
        self._udp_port = udp_port
        self._tcp_port = tcp_port
        self.source_id = source_id
        self._udp: asyncio.DatagramTransport | None = None
        self._tcp: asyncio.Server | None = None
        self._clients: set[asyncio.Task[None]] = set()

    @property
    def udp_address(self) -> tuple[str, int] | None:
        if self._udp is None:
            return None
        addr = self._udp.get_extra_info("sockname")
        return addr[0], addr[1]

    @property
    def tcp_address(self) -> tuple[str, int] | None:
        if self._tcp is None or not self._tcp.sockets:
            return None
        addr = self._tcp.sockets[0].getsockname()
        return addr[0], addr[1]

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        if self._udp_port is not None:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _UDPProtocol(self._service, self.source_id), local_addr=(self._host, self._udp_port)
            )
            self._udp = transport
        if self._tcp_port is not None:
            self._tcp = await asyncio.start_server(self._handle_tcp, self._host, self._tcp_port, limit=MAX_FRAME)
        logger.info("syslog dinleyici başladı", extra={"udp": self.udp_address, "tcp": self.tcp_address})

    async def stop(self) -> None:
        if self._udp is not None:
            self._udp.close()
            self._udp = None
        if self._tcp is not None:
            self._tcp.close()
            for task in list(self._clients):
                task.cancel()
            await asyncio.gather(*self._clients, return_exceptions=True)
            await self._tcp.wait_closed()
            self._tcp = None

    async def _handle_tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._clients.add(task)
        try:
            while True:
                frame = await read_frame(reader)
                if frame is None:
                    break
                if frame.strip():
                    await self._service.submit(RawRecord(self.source_id, frame, None, "syslog"))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError, ConnectionError) as exc:
            logger.warning("syslog TCP bağlantısı kapatıldı", extra={"error": str(exc)})
        finally:
            if task is not None:
                self._clients.discard(task)
            writer.close()


async def read_frame(reader: asyncio.StreamReader) -> bytes | None:
    first = await reader.read(1)
    if not first:
        return None
    if first.isdigit():
        digits = first + await reader.readuntil(b" ")
        length = int(digits[:-1])
        if length > MAX_FRAME:
            raise ValueError(f"çerçeve çok büyük: {length}")
        return await reader.readexactly(length)
    rest = await reader.readline()
    return (first + rest).rstrip(b"\r\n")
