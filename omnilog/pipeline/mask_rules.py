"""Maskeleme kuralları ve doğrulayıcılar (Luhn, TCKN, IBAN mod-97).

Her kural; metin içinde değeri bulan regex'ler, yanlış pozitifleri eleyen bir doğrulayıcı ve
``attributes`` içinde anahtar adından hassasiyet çıkarımı için anahtar kalıpları taşır.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

_KV_VALUE = r"""["']?\s*[:=]\s*["']?(?P<v>[^\s"'&,;}\]<>]+)"""


@dataclass(frozen=True)
class MaskRule:
    name: str
    patterns: tuple[str, ...]
    ignore_case: bool = False
    validator: Callable[[str], bool] | None = None
    #: Kimlik bilgisi türü mü? (partial modda bile son 4 hane gösterilmez)
    secret: bool = False
    #: ``attributes`` anahtar adında geçerse değerin tamamı maskelenir.
    key_hints: tuple[str, ...] = ()
    #: Ucuz ön kontrol: küçük harfli metinde bunlardan biri yoksa regex hiç çalıştırılmaz.
    triggers: tuple[str, ...] = ()
    #: Metinde hiç rakam yoksa kural atlanır (kart, TCKN, IBAN, telefon).
    needs_digit: bool = False
    compiled: tuple[re.Pattern[str], ...] = field(init=False, compare=False, repr=False)
    trigger_re: re.Pattern[str] | None = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        flags = re.IGNORECASE if self.ignore_case else 0
        object.__setattr__(self, "compiled", tuple(re.compile(p, flags) for p in self.patterns))
        trigger = re.compile("|".join(re.escape(t) for t in self.triggers)) if self.triggers else None
        object.__setattr__(self, "trigger_re", trigger)


def luhn_valid(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def tckn_valid(value: str) -> bool:
    if len(value) != 11 or not value.isdigit() or value[0] == "0":
        return False
    d = [int(c) for c in value]
    d10 = ((d[0] + d[2] + d[4] + d[6] + d[8]) * 7 - (d[1] + d[3] + d[5] + d[7])) % 10
    d11 = sum(d[:10]) % 10
    return d[9] == d10 and d[10] == d11


def iban_valid(value: str) -> bool:
    compact = value.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    try:
        numeric = "".join(str(int(ch, 36)) for ch in rearranged)
    except ValueError:
        return False
    return int(numeric) % 97 == 1


def phone_valid(value: str) -> bool:
    return 10 <= sum(c.isdigit() for c in value) <= 15


BUILTIN_RULES: tuple[MaskRule, ...] = (
    MaskRule(
        "authorization",
        (
            r"(?<![\w-])(?:proxy-)?authorization" + r"""["']?\s*[:=]\s*["']?(?P<v>(?:bearer|basic|digest|token)\s+[^\s"',;]+|[^\s"',;]+)""",
            r"\b(?:bearer|basic)\s+(?P<v>[A-Za-z0-9\-._~+/]{8,}=*)",
        ),
        ignore_case=True,
        secret=True,
        key_hints=("authorization",),
        triggers=("authorization", "bearer", "basic"),
    ),
    MaskRule(
        "password",
        (
            r"(?:password|passwd|pwd|secret)[\w-]*" + _KV_VALUE,
            r"\b[a-z][a-z0-9+.-]*://[^:/\s@]+:(?P<v>[^@\s/]+)@",  # DSN: scheme://user:PAROLA@host
        ),
        ignore_case=True,
        secret=True,
        key_hints=("password", "passwd", "pwd", "secret", "credential"),
        triggers=("pass", "pwd", "secret", "://"),
    ),
    MaskRule(
        "api_key",
        (
            r"(?:api[_-]?key|apikey|api[_-]?secret|private[_-]?key)[\w-]*" + _KV_VALUE,
            r"\b(?P<v>(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,})\b",
            r"\b(?P<v>AKIA[0-9A-Z]{16})\b",
            r"\b(?P<v>gh[pousr]_[A-Za-z0-9]{30,})\b",
            r"\b(?P<v>xox[abprs]-[A-Za-z0-9-]{10,})\b",
        ),
        ignore_case=True,
        secret=True,
        key_hints=("api_key", "apikey", "api-key", "x-api-key", "api_secret", "private_key"),
        triggers=("api", "key", "sk_", "pk_", "rk_", "akia", "gh", "xox"),
    ),
    MaskRule(
        "token",
        (
            r"(?:token|jwt|session_?id|sessionid|cookie)[\w-]*" + _KV_VALUE,
            r"\b(?P<v>eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,})",
        ),
        ignore_case=True,
        secret=True,
        key_hints=("token", "jwt", "session_id", "sessionid", "cookie", "set-cookie"),
        triggers=("token", "jwt", "session", "cookie", "eyj"),
    ),
    MaskRule(
        "iban",
        (r"\b(?P<v>[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?)\b",),
        validator=iban_valid,
        key_hints=("iban",),
        needs_digit=True,
    ),
    MaskRule(
        "credit_card",
        (r"(?<![\d-])(?P<v>\d(?:[ -]?\d){12,18})(?![\d-])",),
        validator=luhn_valid,
        key_hints=("card_number", "cardnumber", "credit_card", "cc_number", "pan"),
        needs_digit=True,
    ),
    MaskRule(
        "tckn",
        (r"(?<!\d)(?P<v>[1-9]\d{10})(?!\d)",),
        validator=tckn_valid,
        key_hints=("tckn", "tc_kimlik", "tckimlik", "national_id"),
        needs_digit=True,
    ),
    MaskRule(
        "phone",
        (
            r"(?<![\w+])(?P<v>(?:\+|00)[1-9]\d{0,2}[ .-]?\(?\d{2,4}\)?[ .-]?\d{3}[ .-]?\d{2,4}(?:[ .-]?\d{2})?)(?![\w])",
            r"(?<![\w+])(?P<v>0?5\d{2}[ .-]?\d{3}[ .-]?\d{2}[ .-]?\d{2})(?!\w)",
        ),
        validator=phone_valid,
        key_hints=("phone", "msisdn", "gsm", "mobile"),
        needs_digit=True,
    ),
    MaskRule(
        "email",
        (r"(?P<v>\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b)",),
        key_hints=("email", "e_mail", "mail"),
        triggers=("@",),
    ),
)

#: Yapılandırmadaki takma adlar.
RULE_ALIASES: dict[str, tuple[str, ...]] = {
    "token": ("token", "api_key", "authorization"),
}
