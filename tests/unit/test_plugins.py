"""Genişletilebilirlik kanıtı: çekirdeğe dokunmadan yeni format ve yeni kanal."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from omnilog.app import load_plugins
from omnilog.config.schema import SourceConfig
from omnilog.core.models import LogLevel
from omnilog.notifiers import NOTIFIERS, NotifierContext
from omnilog.parsers import PARSERS, ParserFactory
from tests.unit.test_notifiers import anomaly

load_plugins(["examples.plugins.logfmt_parser", "examples.plugins.teams_notifier"])


def test_logfmt_plugin_registered_and_parses() -> None:
    assert "logfmt" in PARSERS
    f = ParserFactory([SourceConfig(id="go-svc", format="logfmt")])
    e = f.parse("go-svc", 'ts=2026-01-01T10:00:00Z level=warn msg="disk \\"almost\\" full" path=/var used=91')
    assert e is not None and e.level is LogLevel.WARN
    assert e.message == 'disk "almost" full' and e.attributes == {"path": "/var", "used": "91"}


def test_logfmt_autodetect_and_broken() -> None:
    f = ParserFactory([])
    e = f.parse("unknown", 'level=error msg="boom" code=7')
    assert e is not None and e.level is LogLevel.ERROR and not e.parse_error
    broken = f.parse("go-svc-2", "   ")
    assert broken is not None and broken.parse_error


@respx.mock
async def test_teams_plugin_sends_adaptive_card() -> None:
    route = respx.post("https://teams.test/hook").mock(return_value=httpx.Response(202))
    async with httpx.AsyncClient() as client:
        n = NOTIFIERS.get("teams")({"webhook_url": "https://teams.test/hook"}, NotifierContext(client))
        await n.send(anomaly())
    card = json.loads(route.calls[0].request.content)
    content = card["attachments"][0]["content"]
    assert content["type"] == "AdaptiveCard" and "payment-api" in content["body"][0]["text"]


def test_unknown_plugin_module_fails_fast() -> None:
    with pytest.raises(ModuleNotFoundError):
        load_plugins(["examples.plugins.does_not_exist"])
