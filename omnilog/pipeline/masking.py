"""MaskingProcessor: hassas veriyi ``message``, iç içe ``attributes`` ve ``raw`` içinde maskeler.

İki katmanlı çalışır:
1. **Anahtar bazlı**: ``attributes`` içinde anahtar adı hassas görünen (``password``, ``Authorization``,
   ``card_number`` ...) değerlerin tamamı maskelenir.
2. **Değer bazlı**: Tüm metinler kural regex'leriyle taranır; kart (Luhn), TCKN (sağlama) ve IBAN
   (mod-97) doğrulayıcıyla yanlış pozitif elenir.

Bulunan değerler önce özel Unicode yer tutucularıyla değiştirilir ve en sonda maske metniyle
yer değiştirir: böylece bir kuralın çıktısı (ör. hash'teki rakamlar) başka bir kurala yeniden takılmaz.
Her kuralın ucuz bir ön kontrolü vardır (anahtar kelime alt dizesi / rakam varlığı); koşulu
sağlamayan metinlerde o kuralın regex'i hiç çalıştırılmaz. Anahtar kalıpları anahtar kelimeyle
başlar (``[\\w-]*`` öneki yok), böylece regex motoru her pozisyonda geri izleme yapmaz.
"""

from __future__ import annotations

import functools
import hashlib
import os
import re
from collections.abc import Mapping
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnilog.core.interfaces import Processor
from omnilog.core.models import LogEvent
from omnilog.pipeline.base import BuildContext, register_processor
from omnilog.pipeline.mask_rules import BUILTIN_RULES, RULE_ALIASES, MaskRule

MaskMode = Literal["full", "partial", "hash"]
FULL_MASK = "[REDACTED]"
_RULES_BY_NAME = {r.name: r for r in BUILTIN_RULES}
_DIGIT_RE = re.compile(r"\d")
_SENTINEL_RE = re.compile("([-]+)")
_MAX_DEPTH = 32


class CustomRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    pattern: str
    secret: bool = False
    key_hints: list[str] = Field(default_factory=list)

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, v: str) -> str:
        try:
            re.compile(v)
        except re.error as exc:
            raise ValueError(f"geçersiz regex: {exc}") from exc
        return v


class MaskOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[str] = Field(default_factory=lambda: [r.name for r in BUILTIN_RULES])
    mode: MaskMode = "partial"
    rule_modes: dict[str, MaskMode] = Field(default_factory=dict)
    custom: list[CustomRule] = Field(default_factory=list)
    hash_salt_env: str = "OMNILOG_HASH_SALT"
    mask_raw: bool = True

    @field_validator("rules")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        unknown = [r for r in v if r not in _RULES_BY_NAME and r not in RULE_ALIASES]
        if unknown:
            raise ValueError(f"bilinmeyen maske kuralları: {unknown}. Geçerli: {sorted(_RULES_BY_NAME)}")
        return v


class Masker:
    """Saf maskeleme motoru (işlemciden bağımsız; anomali örnekleri için de kullanılır)."""

    def __init__(self, options: MaskOptions | None = None, *, salt: str | None = None) -> None:
        self.options = options or MaskOptions()
        names: list[str] = []
        for name in self.options.rules:
            for expanded in RULE_ALIASES.get(name, (name,)):
                if expanded not in names:
                    names.append(expanded)
        # Kimlik bilgisi kuralları önce, sonra uzun sayılar (IBAN/kart) kısa olanlardan önce.
        ordered = [r for r in BUILTIN_RULES if r.name in names]
        ordered += [
            MaskRule(c.name, (c.pattern if "(?P<v>" in c.pattern else f"(?P<v>{c.pattern})",), secret=c.secret,
                     key_hints=tuple(c.key_hints))
            for c in self.options.custom
        ]
        self.rules = ordered
        self._key_rules: list[tuple[str, MaskRule]] = [
            (_norm_key(hint), r) for r in ordered for hint in r.key_hints
        ]
        self._salt = salt if salt is not None else os.environ.get(self.options.hash_salt_env, "")

    # --- public API ------------------------------------------------------------------------------
    def mask_text(self, text: str) -> str:
        if not text:
            return text
        lowered = text.lower()
        has_digit = _DIGIT_RE.search(text) is not None
        replacements: list[str] = []
        for rule in self.rules:
            if rule.needs_digit and not has_digit:
                continue
            if rule.trigger_re is not None and rule.trigger_re.search(lowered) is None:
                continue
            for pattern in rule.compiled:
                text = pattern.sub(functools.partial(self._replace, rule=rule, replacements=replacements), text)
        if not replacements:
            return text
        return _SENTINEL_RE.sub(lambda m: replacements[_decode_index(m.group(1))], text)

    def mask_value(self, value: Any, depth: int = 0) -> Any:
        if depth > _MAX_DEPTH:
            return FULL_MASK
        if isinstance(value, str):
            return self.mask_text(value)
        if isinstance(value, Mapping):
            return {k: self._mask_item(str(k), v, depth) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [self.mask_value(v, depth + 1) for v in value]
        return value

    def mask_event(self, event: LogEvent) -> LogEvent:
        event.message = self.mask_text(event.message)
        if event.attributes:
            event.attributes = self.mask_value(event.attributes)
        if self.options.mask_raw:
            event.raw = self.mask_text(event.raw)
        return event

    # --- internals -------------------------------------------------------------------------------
    def _mask_item(self, key: str, value: Any, depth: int) -> Any:
        rule = self._rule_for_key(key)
        if rule is not None and value is not None and not isinstance(value, (Mapping, list, tuple, set, bool)):
            return self._mask(str(value), rule)
        return self.mask_value(value, depth + 1)

    def _rule_for_key(self, key: str) -> MaskRule | None:
        norm = _norm_key(key)
        for hint, rule in self._key_rules:
            if hint in norm:
                return rule
        return None

    def _replace(self, match: re.Match[str], rule: MaskRule, replacements: list[str]) -> str:
        value = match.group("v")
        if rule.validator is not None and not rule.validator(value):
            return match.group(0)
        replacements.append(self._mask(value, rule))
        start, end = match.span("v")
        offset = match.start()
        whole = match.group(0)
        token = "" + _encode_index(len(replacements) - 1) + ""
        return whole[: start - offset] + token + whole[end - offset :]

    def _mask(self, value: str, rule: MaskRule) -> str:
        mode = self.options.rule_modes.get(rule.name, self.options.mode)
        if mode == "hash":
            digest = hashlib.sha256((self._salt + value).encode("utf-8")).hexdigest()[:16]
            return f"[sha256:{digest}]"
        if mode == "partial" and not rule.secret:
            compact = value.replace(" ", "").replace("-", "")
            if len(compact) > 4:
                return "*" * (len(compact) - 4) + compact[-4:]
        return FULL_MASK


def _norm_key(key: str) -> str:
    return key.lower().replace("-", "_")


def _encode_index(i: int) -> str:
    chars = []
    while True:
        i, r = divmod(i, 0x1700)
        chars.append(chr(0xE100 + r))
        if i == 0:
            return "".join(chars)


def _decode_index(s: str) -> int:
    return sum((ord(c) - 0xE100) * (0x1700**n) for n, c in enumerate(s))


class MaskingProcessor(Processor):
    name: ClassVar[str] = "mask"
    critical: ClassVar[bool] = True

    def __init__(self, masker: Masker) -> None:
        self.masker = masker

    async def process(self, event: LogEvent) -> LogEvent | None:
        return self.masker.mask_event(event)


@register_processor("mask", "masking")
def build_mask(options: Mapping[str, Any], ctx: BuildContext) -> Processor:
    masker = Masker(MaskOptions.model_validate(dict(options)))
    ctx.shared["masker"] = masker
    return MaskingProcessor(masker)
