from __future__ import annotations

from datetime import datetime, timezone

import pytest

from omnilog.config.schema import SourceConfig
from omnilog.core.models import LogLevel
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.parsers import (
    CsvParseStrategy,
    JsonParseStrategy,
    ParseError,
    ParserFactory,
    RawTextParser,
    SkipRecord,
    SyslogParseStrategy,
)

# --- JSON ---------------------------------------------------------------------------------------


def test_json_valid() -> None:
    p = JsonParseStrategy("payment-api")
    e = p.parse(b'{"@timestamp":"2026-01-02T03:04:05Z","severity":"warning","msg":"slow","user":"u1"}')
    assert e.level is LogLevel.WARN
    assert e.message == "slow"
    assert e.timestamp == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert e.attributes == {"user": "u1"}
    assert e.source == "payment-api"
    assert not e.tags


def test_json_missing_fields_are_tagged() -> None:
    e = JsonParseStrategy("s").parse('{"foo": 1}')
    assert {"timestamp_missing", "level_missing", "message_missing"} <= e.tags
    assert e.level is LogLevel.INFO and e.message == ""
    assert e.timestamp.tzinfo is not None


def test_json_invalid_timestamp_and_structured_message() -> None:
    e = JsonParseStrategy("s").parse('{"time":"yesterday","level":"ERROR","message":{"a":1}}')
    assert "timestamp_invalid" in e.tags
    assert e.message == '{"a": 1}'


def test_json_field_map() -> None:
    p = JsonParseStrategy("s", {"field_map": {"when": "timestamp", "sev": "level", "body": "message"}})
    e = p.parse('{"when": 1772359200, "sev": 3, "body": "x"}')
    assert e.level is LogLevel.ERROR and e.message == "x"
    assert e.timestamp.year == 2026


@pytest.mark.parametrize("raw", ['{"broken": ', "[1,2]", "42", ""])
def test_json_broken(raw: str) -> None:
    with pytest.raises(ParseError):
        JsonParseStrategy("s").parse(raw)


def test_json_sniff() -> None:
    assert JsonParseStrategy.sniff('{"a":1}') == 1.0
    assert JsonParseStrategy.sniff('{"a":') == 0.0
    assert JsonParseStrategy.sniff("{nope}") == 0.1
    assert JsonParseStrategy.sniff("plain") == 0.0


# --- CSV ----------------------------------------------------------------------------------------

COLS = {"csv_columns": ["timestamp", "level", "service", "message"]}


def test_csv_valid_with_configured_columns() -> None:
    e = CsvParseStrategy("legacy", COLS).parse('2026-01-01T00:00:00Z,ERROR,billing,"charge failed, retrying"')
    assert e.level is LogLevel.ERROR
    assert e.message == "charge failed, retrying"
    assert e.attributes == {"service": "billing"}


def test_csv_header_is_skipped() -> None:
    with pytest.raises(SkipRecord):
        CsvParseStrategy("legacy", COLS).parse("timestamp,level,service,message")


def test_csv_missing_and_extra_columns() -> None:
    p = CsvParseStrategy("legacy", COLS)
    short = p.parse("2026-01-01T00:00:00Z,INFO")
    assert {"csv_missing_columns", "message_missing"} <= short.tags
    extra = p.parse("2026-01-01T00:00:00Z,INFO,svc,msg,x,y")
    assert extra.attributes["_extra"] == ["x", "y"] and "csv_extra_columns" in extra.tags


def test_csv_field_map_and_delimiter() -> None:
    p = CsvParseStrategy("s", {"csv_columns": ["ts", "sev", "text"], "field_map": {"ts": "timestamp", "sev": "level", "text": "message"}, "delimiter": ";"})
    e = p.parse("1772359200;warning;hello")
    assert e.level is LogLevel.WARN and e.message == "hello" and e.attributes == {}


@pytest.mark.parametrize("raw", ["", "   ", 'a,"unterminated'])
def test_csv_broken(raw: str) -> None:
    with pytest.raises(ParseError):
        CsvParseStrategy("s").parse(raw)


def test_csv_sniff() -> None:
    assert CsvParseStrategy.sniff("a,b,c") == 0.3
    assert CsvParseStrategy.sniff('{"a":1,"b":2,"c":3}') == 0.0
    assert CsvParseStrategy.sniff("a b") == 0.0


# --- Syslog -------------------------------------------------------------------------------------

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)


def test_syslog_rfc5424_with_structured_data() -> None:
    raw = '<165>1 2026-06-15T10:00:00.003Z router1 bgpd 2112 ID47 [exampleSDID@32473 iut="3" eventSource="Appl\\]ication"][meta x="1"] ﻿BGP peer down'
    e = SyslogParseStrategy("edge-routers").parse(raw)
    assert e.level is LogLevel.INFO  # severity 5 (notice)
    assert e.message == "BGP peer down"
    assert e.attributes["host"] == "router1" and e.attributes["app_name"] == "bgpd"
    assert e.attributes["procid"] == "2112" and e.attributes["msgid"] == "ID47"
    assert e.attributes["syslog_facility"] == "local4"
    assert e.attributes["structured_data"]["exampleSDID@32473"]["eventSource"] == "Appl]ication"
    assert e.attributes["structured_data"]["meta"] == {"x": "1"}
    assert e.timestamp == datetime(2026, 6, 15, 10, 0, 0, 3000, tzinfo=timezone.utc)


def test_syslog_rfc5424_nil_values() -> None:
    e = SyslogParseStrategy("s").parse("<12>1 - - - - - - only message")
    assert e.level is LogLevel.WARN  # 12 & 7 = 4
    assert e.message == "only message"
    assert "timestamp_missing" in e.tags
    assert "host" not in e.attributes


def test_syslog_rfc3164() -> None:
    p = SyslogParseStrategy("s", now=NOW)
    e = p.parse("<34>Jun 15 11:22:33 mymachine su[123]: 'su root' failed for lonvick")
    assert e.level is LogLevel.FATAL  # severity 2
    assert e.attributes["host"] == "mymachine"
    assert e.attributes["app_name"] == "su" and e.attributes["procid"] == "123"
    assert e.message == "'su root' failed for lonvick"
    assert e.timestamp == datetime(2026, 6, 15, 11, 22, 33, tzinfo=timezone.utc)


def test_syslog_rfc3164_year_rollover_and_no_tag() -> None:
    p = SyslogParseStrategy("s", now=datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc))
    e = p.parse("<13>Dec 31 23:59:59 host plain text without tag")
    assert e.timestamp.year == 2025
    assert e.message == "plain text without tag"


@pytest.mark.parametrize(
    "raw",
    [
        "no pri here",
        "<999>1 2026-01-01T00:00:00Z h a p m - x",
        "<13>1 2026-01-01T00:00:00Z h a",
        "<13>Foo 99 99:99:99 host x",
        "<13>Jun 31 10:00:00 host x",
        '<13>1 2026-01-01T00:00:00Z h a p m [id k="unterminated',
        "<13>1 2026-01-01T00:00:00Z h a p m [id k=nope]",
        '<13>1 2026-01-01T00:00:00Z h a p m [id k="v"',
        "<13>1 2026-01-01T00:00:00Z h a p m x",
    ],
)
def test_syslog_broken(raw: str) -> None:
    with pytest.raises(ParseError):
        SyslogParseStrategy("s", now=NOW).parse(raw)


# --- Raw ----------------------------------------------------------------------------------------


def test_raw_guesses_level() -> None:
    assert RawTextParser("s").parse("something ERROR happened\n").level is LogLevel.ERROR
    e = RawTextParser("s").parse(b"\xef\xbb\xbfjust text")
    assert e.level is LogLevel.INFO and e.message == "just text" and "unstructured" in e.tags


# --- Factory ------------------------------------------------------------------------------------


def make_factory(metrics: OmniLogMetrics | None = None) -> ParserFactory:
    sources = [
        SourceConfig(id="payment-api", format="json"),
        SourceConfig.model_validate({"id": "legacy-billing", "format": "csv", **COLS}),
        SourceConfig(id="edge-routers", format="syslog"),
        SourceConfig(id="auto"),
    ]
    return ParserFactory(sources, metrics=metrics)


def test_factory_uses_source_config() -> None:
    f = make_factory()
    e = f.parse("legacy-billing", "2026-01-01T00:00:00Z,ERROR,billing,boom")
    assert e is not None and e.attributes["service"] == "billing"
    assert f.parse("legacy-billing", "timestamp,level,service,message") is None


def test_factory_content_type_and_transport() -> None:
    f = make_factory()
    e = f.parse("unknown", '{"level":"error","message":"x"}', content_type="application/json; charset=utf-8")
    assert e is not None and e.level is LogLevel.ERROR
    e2 = f.parse("unknown", "<11>1 - h a - - - m", transport="syslog")
    assert e2 is not None and e2.level is LogLevel.ERROR
    assert f.resolve_format("unknown", content_type="text/plain") is None


def test_factory_autodetects_and_tags_mismatch() -> None:
    f = make_factory()
    e = f.parse("auto", '{"level":"warn","msg":"m"}')
    assert e is not None and e.level is LogLevel.WARN and not e.parse_error
    mismatch = f.parse("payment-api", "<11>1 - h a - - - syslog in json source")
    assert mismatch is not None and "format_mismatch" in mismatch.tags and not mismatch.parse_error


def test_factory_falls_back_to_raw_and_never_raises(metrics: OmniLogMetrics) -> None:
    f = make_factory(metrics)
    e = f.parse("payment-api", "this is not json at all")
    assert e is not None and e.parse_error
    assert "json" in e.attributes["parse_error_reason"]
    assert metrics.parse_errors.value(source="payment-api") == 1
    unknown = f.parse("nobody", b"\xff\xfe garbage")
    assert unknown is not None and unknown.parse_error


def test_factory_detected_parser_failure_falls_back() -> None:
    f = make_factory()
    e = f.parse("auto", "<13>Foo 99 bad syslog")
    assert e is not None and e.parse_error and "syslog" in e.attributes["parse_error_reason"]


def test_factory_skip_from_autodetected_csv() -> None:
    f = ParserFactory([])
    assert f.parse("x", "timestamp,level,message") is None


def test_factory_rejects_unknown_source_format() -> None:
    with pytest.raises(KeyError):
        ParserFactory([SourceConfig(id="a", format="nope")])


def test_factory_caches_and_bounds_parsers() -> None:
    f = ParserFactory([], cache_size=2)
    p1 = f.create_parser("a", "json")
    assert f.create_parser("a", "ndjson") is p1
    f.create_parser("b", "json")
    f.create_parser("c", "json")
    assert f.create_parser("a", "json") is not p1


def test_factory_survives_crashing_sniff() -> None:
    from omnilog.core.registry import Registry
    from omnilog.parsers.base import LogParser

    class Boom(JsonParseStrategy):
        @classmethod
        def sniff(cls, text: str) -> float:
            raise RuntimeError("x")

    reg: Registry[type[LogParser]] = Registry("parser")
    reg.add("boom", Boom)
    reg.add("raw", RawTextParser)
    f = ParserFactory([], registry=reg)
    e = f.parse("s", "anything")
    assert e is not None and e.parse_error
