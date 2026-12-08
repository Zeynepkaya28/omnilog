"""Dosya takibi (``tail -F`` benzeri), log rotation'a dayanıklı.

Her yoklamada yol yeniden ``stat`` edilir: inode/dosya kimliği değiştiyse (rename + yeni dosya)
eski tanıtıcıdaki kalan satırlar okunur ve yeni dosya baştan açılır; dosya küçüldüyse
(``copytruncate``) baştan okunur. Yarım satırlar bir sonraki yoklamaya kadar tamponda bekler.

Windows'ta açık bir dosya yeniden adlandırılamadığından (rotation'ı engellememek için)
``keep_open=False`` varsayılandır: her yoklamada dosya açılır, konumdan okunur ve kapatılır.
Bu modda rotation anında son yoklamadan sonra eski dosyaya yazılan satırlar kaçabilir.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import BinaryIO

from omnilog.ingest.service import IngestService, RawRecord

logger = logging.getLogger("omnilog.ingest.file")


class FileTailer:
    def __init__(
        self,
        path: str,
        source_id: str,
        service: IngestService,
        *,
        from_beginning: bool = False,
        poll_interval: float = 0.5,
        keep_open: bool | None = None,
    ) -> None:
        self.path = path
        self.source_id = source_id
        self._service = service
        self._from_beginning = from_beginning
        self._poll = poll_interval
        self._fh: BinaryIO | None = None
        self._ident: tuple[int, int] | None = None
        self._buffer = b""
        self._task: asyncio.Task[None] | None = None
        self._first_open = True
        self._pos = 0
        self._keep_open = (os.name != "nt") if keep_open is None else keep_open

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"omnilog-tail-{self.source_id}")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._close()

    async def _run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception:
                logger.exception("dosya takibi hatası", extra={"path": self.path})
            await asyncio.sleep(self._poll)

    async def poll_once(self) -> int:
        """Yeni satırları kuyruğa koyar; gönderilen satır sayısını döner."""
        sent = 0
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return 0
        ident = (st.st_dev, st.st_ino)
        if self._ident is not None and ident != self._ident:
            if self._fh is not None:
                sent += await self._read_available()  # rotate: eski dosyanın kalanını oku
            self._close()
            self._pos = 0
        if self._ident is None:
            self._ident = ident
            if self._first_open and not self._from_beginning:
                self._pos = st.st_size
            self._first_open = False
        if st.st_size < self._pos:  # copytruncate
            self._pos = 0
            self._buffer = b""
        if self._fh is None:
            self._fh = open(self.path, "rb")  # noqa: SIM115 - tanıtıcı yoklamalar arasında yönetilir
            self._fh.seek(self._pos)
        try:
            sent += await self._read_available()
        finally:
            if not self._keep_open:
                self._release()
        return sent

    def _release(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def _close(self) -> None:
        self._release()
        self._ident = None
        self._buffer = b""

    async def _read_available(self) -> int:
        if self._fh is None:
            return 0
        chunk = self._fh.read()
        self._pos = self._fh.tell()
        if not chunk:
            return 0
        data = self._buffer + chunk
        lines = data.split(b"\n")
        self._buffer = lines.pop()
        sent = 0
        for line in lines:
            line = line.rstrip(b"\r")
            if line.strip():
                await self._service.submit(RawRecord(self.source_id, line, None, "file"))
                sent += 1
        return sent
