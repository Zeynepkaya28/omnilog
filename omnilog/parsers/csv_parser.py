"""CSV stratejisi. Sütun adları (``csv_columns``) ve başlık eşlemesi (``field_map``)
yapılandırılabilir; standart olmayan sütunlar ``attributes``'a gider."""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from omnilog.core.models import LogEvent
from omnilog.parsers.base import LogParser, ParseError, SkipRecord
from omnilog.parsers.registry import register_parser

STANDARD_FIELDS = frozenset({"timestamp", "level", "message"})


class CsvOptions(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    columns: list[str] = Field(default_factory=lambda: ["timestamp", "level", "message"], alias="csv_columns")
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    field_map: dict[str, str] = Field(default_factory=dict)
    skip_header: bool = True


@register_parser("csv")
class CsvParseStrategy(LogParser):
    content_types = ("text/csv", "application/csv")

    def __init__(self, source: str, options: Mapping[str, Any] | None = None) -> None:
        super().__init__(source, options)
        self.config = CsvOptions.model_validate(dict(options or {}))
        self._header = [c.lower() for c in self.config.columns]

    def parse(self, raw: bytes | str) -> LogEvent:
        text = self.decode(raw).rstrip("\r\n")
        if not text.strip():
            raise ParseError("boş CSV satırı")
        try:
            row = next(csv.reader(io.StringIO(text), delimiter=self.config.delimiter, strict=True))
        except (csv.Error, StopIteration) as exc:
            raise ParseError(f"geçersiz CSV: {exc}") from exc
        if self.config.skip_header and [c.strip().lower() for c in row] == self._header:
            raise SkipRecord("CSV başlık satırı")

        fields: dict[str, Any] = {}
        attrs: dict[str, Any] = {}
        tags: set[str] = set()
        for name, value in zip(self.config.columns, row):
            target = self.config.field_map.get(name, name)
            (fields if target in STANDARD_FIELDS else attrs)[target] = value
        if len(row) < len(self.config.columns):
            tags.add("csv_missing_columns")
        elif len(row) > len(self.config.columns):
            attrs["_extra"] = row[len(self.config.columns) :]
            tags.add("csv_extra_columns")
        return self.build_event(
            raw=text,
            timestamp=fields.get("timestamp"),
            level=fields.get("level"),
            message=fields.get("message"),
            attributes=attrs,
            tags=tags,
        )

    @classmethod
    def sniff(cls, text: str) -> float:
        stripped = text.strip()
        if not stripped or stripped[0] in "{[<" or "\n" in stripped:
            return 0.0
        return 0.3 if stripped.count(",") >= 2 else 0.0
