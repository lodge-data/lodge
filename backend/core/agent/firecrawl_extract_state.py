"""Durable in-run state for paginated Firecrawl extraction."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from backend.core.connectors.sources.firecrawl.structured_extraction import (
    ExtractionContract,
    validated_extraction_rows,
)

_PROFILE_KEYS = ("profile_url", "bio_url", "athlete_url", "url")
_NAME_KEYS = ("name", "athlete_name", "athlete_name_normalized", "athlete_name_raw")
_IDENTITY_CONTEXT_KEYS = (
    "hometown",
    "hometown_normalized",
    "height",
    "height_raw",
    "class_year",
    "class_year_raw",
)
_VALIDATED_PAGE_MAX_CHARS = 10_000


@dataclass
class CachedExtractionSource:
    markdown: str
    title: str | None
    retrieved_at: str
    sha256: str
    contract_fingerprint: str
    served_ranges: list[tuple[int, int]] = field(default_factory=list)
    checkpointed_records: OrderedDict[str, dict[str, Any]] = field(default_factory=OrderedDict)
    validated_records: list[dict[str, Any]] | None = None
    record_count_hint: int | None = None
    record_count_hint_kind: str | None = None

    def record_served(self, start: int, end: int) -> None:
        self.served_ranges.append((start, end))
        merged: list[tuple[int, int]] = []
        for range_start, range_end in sorted(self.served_ranges):
            if not merged or range_start > merged[-1][1]:
                merged.append((range_start, range_end))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], range_end))
        self.served_ranges = merged

    @property
    def fully_served(self) -> bool:
        return bool(
            self.served_ranges
            and self.served_ranges[0][0] == 0
            and self.served_ranges[0][1] >= len(self.markdown)
        )

    @property
    def next_unserved_offset(self) -> int:
        if not self.served_ranges or self.served_ranges[0][0] > 0:
            return 0
        return self.served_ranges[0][1]


def contract_fingerprint(contract: ExtractionContract) -> str:
    payload = {
        "records_field": contract.records_field,
        "schema": contract.schema,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def checkpoint_records(
    source: CachedExtractionSource,
    contract: ExtractionContract,
    records: Any,
    *,
    url: str,
) -> int:
    if not isinstance(records, list):
        raise ValueError("chunk_records must be an array")
    validated = validated_extraction_rows(
        contract,
        {contract.records_field: records},
        url=url,
        fetched_at=source.retrieved_at,
    )
    for row in validated:
        record = {column: row.get(column) for column in contract.columns}
        key = _record_key(record)
        existing = source.checkpointed_records.get(key)
        if existing is None:
            source.checkpointed_records[key] = record
            continue
        existing.update(
            {field: value for field, value in record.items() if value not in (None, "", [], {})}
        )
    source.validated_records = None
    return len(source.checkpointed_records)


def validated_page(
    source: CachedExtractionSource,
    *,
    offset: int,
) -> tuple[list[dict[str, Any]], int | None]:
    records = source.validated_records or []
    if offset < 0 or (records and offset >= len(records)):
        raise ValueError(f"validated_offset must be between 0 and {max(len(records) - 1, 0)}")
    page: list[dict[str, Any]] = []
    encoded_chars = 2
    index = offset
    while index < len(records):
        record = records[index]
        record_chars = len(json.dumps(record, ensure_ascii=False, separators=(",", ":"))) + 1
        if page and encoded_chars + record_chars > _VALIDATED_PAGE_MAX_CHARS:
            break
        if not page and record_chars > _VALIDATED_PAGE_MAX_CHARS:
            raise ValueError(
                "One validated record is too large for lossless model transfer "
                f"({record_chars} characters). Reduce the extraction schema."
            )
        page.append(record)
        encoded_chars += record_chars
        index += 1
    return page, index if index < len(records) else None


def _record_key(record: dict[str, Any]) -> str:
    for key in _PROFILE_KEYS:
        value = _normalized(record.get(key))
        if value:
            return f"url:{value}"
    for key in _NAME_KEYS:
        name = _normalized(record.get(key))
        if not name:
            continue
        context = "|".join(
            value for field in _IDENTITY_CONTEXT_KEYS if (value := _normalized(record.get(field)))
        )
        return f"name:{name}|{context}"
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"record:{hashlib.sha256(encoded.encode('utf-8')).hexdigest()}"


def _normalized(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).casefold()


__all__ = [
    "CachedExtractionSource",
    "checkpoint_records",
    "contract_fingerprint",
    "validated_page",
]
