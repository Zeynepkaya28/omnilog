from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from omnilog.core.bus import EventBus
from omnilog.ingest.filetail import FileTailer
from omnilog.ingest.service import IngestService
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.parsers import ParserFactory
from omnilog.pipeline import Pipeline


def service() -> IngestService:
    m = OmniLogMetrics()
    bus = EventBus()
    return IngestService(ParserFactory([]), Pipeline([], bus=bus, metrics=m), bus, m, queue_size=100)


def lines(svc: IngestService) -> list[bytes]:
    out = []
    while not svc.queue.empty():
        rec = svc.queue.get_nowait()
        out.append(rec.raw if isinstance(rec.raw, bytes) else rec.raw.encode())
    return out


@pytest.mark.parametrize(
    "keep_open",
    [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows açık dosyayı taşıyamaz"))],
)
async def test_tail_follows_appends_partial_lines_and_rotation(tmp_path: Path, keep_open: bool) -> None:
    log = tmp_path / "app.log"
    log.write_bytes(b"old line\n")
    svc = service()
    t = FileTailer(str(log), "app", svc, keep_open=keep_open)
    assert await t.poll_once() == 0  # sondan başlar
    with log.open("ab") as fh:
        fh.write(b"one\ntw")
    assert await t.poll_once() == 1
    with log.open("ab") as fh:
        fh.write(b"o\r\n\n")
    assert await t.poll_once() == 1
    assert lines(svc) == [b"one", b"two"]

    # rotate: rename + yeni dosya. keep_open modunda eski dosyaya son anda yazılan satır da okunur.
    with log.open("ab") as fh:
        fh.write(b"last-in-old\n")
    if not keep_open:
        assert await t.poll_once() == 1
    os.replace(log, tmp_path / "app.log.1")
    log.write_bytes(b"first-in-new\n")
    assert await t.poll_once() == (2 if keep_open else 1)
    assert lines(svc) == [b"last-in-old", b"first-in-new"]

    # copytruncate
    log.write_bytes(b"t\n")
    assert await t.poll_once() == 1
    assert lines(svc) == [b"t"]
    await t.stop()


async def test_tail_missing_file_and_from_beginning(tmp_path: Path) -> None:
    svc = service()
    log = tmp_path / "later.log"
    t = FileTailer(str(log), "app", svc, from_beginning=True, poll_interval=0.01)
    assert await t.poll_once() == 0
    log.write_bytes(b"a\nb\n")
    assert await t.poll_once() == 2
    await t.start()
    await t.stop()
