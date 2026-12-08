from __future__ import annotations

import json

import pytest

from omnilog.core.bus import EventBus
from omnilog.observability.metrics import OmniLogMetrics
from omnilog.pipeline import BuildContext
from omnilog.pipeline.mask_rules import iban_valid, luhn_valid, phone_valid, tckn_valid
from omnilog.pipeline.masking import FULL_MASK, Masker, MaskOptions, _decode_index, _encode_index, build_mask
from tests.conftest import make_event

SECRETS = ["hunter2", "4111111111111111", "10000000146", "ali.veli@example.com", "TR330006100519786457841326"]


def assert_clean(text: str, *secrets: str) -> None:
    for s in secrets:
        assert s not in text, f"{s!r} sızdı: {text}"


def test_validators() -> None:
    assert luhn_valid("4111 1111 1111 1111") and not luhn_valid("4111111111111112") and not luhn_valid("123")
    assert tckn_valid("10000000146") and not tckn_valid("10000000147") and not tckn_valid("01234567890")
    assert iban_valid("TR33 0006 1005 1978 6457 8413 26") and not iban_valid("TR34 0006 1005 1978 6457 8413 26")
    assert not iban_valid("TR12") and not iban_valid("TR33 0006 1005 1978 6457 8413 2!")
    assert phone_valid("+90 532 123 45 67") and not phone_valid("123")


def test_nested_json_attributes() -> None:
    m = Masker()
    attrs = {
        "request": {
            "headers": {"Authorization": "Bearer abc.def.ghi", "X-Api-Key": "k-123456"},
            "body": {"user": {"email": "ali.veli@example.com", "password": "hunter2", "tckn": "10000000146"}},
            "payments": [{"card_number": "4111111111111111"}, "iban TR330006100519786457841326"],
        },
        "count": 3,
        "ok": True,
        "none": None,
    }
    masked = m.mask_value(attrs)
    dumped = json.dumps(masked)
    assert_clean(dumped, *SECRETS, "abc.def.ghi", "k-123456")
    assert masked["request"]["payments"][0]["card_number"] == "************1111"
    assert masked["count"] == 3 and masked["ok"] is True and masked["none"] is None


def test_url_query_string() -> None:
    out = Masker().mask_text(
        "GET /api/login?user=bob&password=P%40ssw0rd&access_token=eyJhbGci.payload.sig&email=ali.veli@example.com HTTP/1.1"
    )
    assert_clean(out, "P%40ssw0rd", "eyJhbGci.payload.sig", "ali.veli@example.com")
    assert "user=bob" in out and "password=[REDACTED]" in out


def test_multiline_stack_trace() -> None:
    trace = (
        "Traceback (most recent call last):\n"
        '  File "app.py", line 10, in connect\n'
        "    db.connect(user='admin', password='hunter2')\n"
        "ConnectionError: auth failed for DSN postgres://admin:hunter2@db:5432/app\n"
        "    card=4111-1111-1111-1111\n"
    )
    out = Masker().mask_text(trace)
    assert_clean(out, "hunter2", "4111-1111-1111-1111")
    assert out.count("\n") == trace.count("\n")
    assert "Traceback" in out


def test_dsn_password_is_masked_via_custom_rule() -> None:
    m = Masker(MaskOptions(custom=[{"name": "dsn", "pattern": r"://[^:/\s]+:(?P<v>[^@\s]+)@", "secret": True}]))  # type: ignore[list-item]
    assert "hunter2" not in m.mask_text("postgres://admin:hunter2@db/app")


def test_modes_full_partial_hash() -> None:
    text = "card 4111111111111111 pw password=hunter2"
    full = Masker(MaskOptions(mode="full")).mask_text(text)
    assert full == f"card {FULL_MASK} pw password={FULL_MASK}"
    partial = Masker(MaskOptions(mode="partial")).mask_text(text)
    assert "************1111" in partial and "password=[REDACTED]" in partial  # sır: partial → full
    hashed = Masker(MaskOptions(mode="hash"), salt="s").mask_text(text)
    assert "[sha256:" in hashed
    assert_clean(hashed, "4111111111111111", "hunter2")
    # aynı değer + aynı tuz → aynı hash (korelasyon mümkün), farklı tuz → farklı
    assert Masker(MaskOptions(mode="hash"), salt="s").mask_text(text) == hashed
    assert Masker(MaskOptions(mode="hash"), salt="t").mask_text(text) != hashed


def test_rule_modes_override_and_subset() -> None:
    m = Masker(MaskOptions(rules=["email", "credit_card"], rule_modes={"email": "full"}))
    out = m.mask_text("a@b.io 4111111111111111 password=x 10000000146")
    assert out.startswith(FULL_MASK) and "************1111" in out
    assert "password=x" in out and "10000000146" in out  # kapsam dışı kurallar


def test_token_alias_covers_api_key_and_authorization() -> None:
    m = Masker(MaskOptions(rules=["token"]))
    out = m.mask_text("Authorization: Bearer abcdefghijk api_key=AKIAABCDEFGHIJKLMNOP")
    assert_clean(out, "abcdefghijk", "AKIAABCDEFGHIJKLMNOP")


def test_no_false_positives_on_plain_numbers() -> None:
    m = Masker()
    text = "order 12345 took 532 ms at 2026-01-01T10:00:00Z id 4111111111111112 tckn-like 12345678901"
    assert m.mask_text(text) == text


def test_mask_output_not_rematched_and_many_replacements() -> None:
    m = Masker(MaskOptions(mode="hash"))
    text = " ".join(["10000000146"] * 50)
    out = m.mask_text(text)
    assert out.count("[sha256:") == 50
    assert all(_decode_index(_encode_index(i)) == i for i in (0, 1, 5887, 5888, 100_000))


def test_deep_nesting_is_bounded() -> None:
    value: object = "x"
    for _ in range(40):
        value = [value]
    out = Masker().mask_value(value)
    assert FULL_MASK in json.dumps(out)


def test_invalid_options() -> None:
    with pytest.raises(ValueError):
        MaskOptions(rules=["nope"])
    with pytest.raises(ValueError):
        MaskOptions(custom=[{"name": "x", "pattern": "("}])  # type: ignore[list-item]


async def test_processor_masks_message_attributes_and_raw() -> None:
    ctx = BuildContext(bus=EventBus(), metrics=OmniLogMetrics())
    proc = build_mask({"rules": ["password", "token", "credit_card", "email", "tckn", "iban"], "mode": "partial"}, ctx)
    assert ctx.shared["masker"] is getattr(proc, "masker")
    raw = '{"msg":"login ali.veli@example.com password=hunter2","card":"4111111111111111"}'
    e = make_event("login ali.veli@example.com password=hunter2", attributes={"card": "4111111111111111", "tc": "10000000146"}, raw=raw)
    out = await proc.process(e)
    assert out is not None
    assert_clean(json.dumps(out.to_dict()), *SECRETS)
