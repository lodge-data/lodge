"""Normalization and Arrow schemas for spill-backed relationship targets."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.modules.ontology.tabular_mapping.common import _json_safe
from backend.modules.ontology.tabular_mapping.valid_time import relationship_declares_interval

_INTEGRAL_TEXT_RE = re.compile(r"^-?\d+\.0+$")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MICROSECOND = timedelta(microseconds=1)


def collapse_integral(value: Any) -> Any:
    safe = _json_safe(value)
    if isinstance(safe, float) and safe.is_integer():
        return int(safe)
    return safe


def join_match_key(value: Any) -> str:
    text_value = str(collapse_integral(value))
    if _INTEGRAL_TEXT_RE.match(text_value):
        text_value = text_value.split(".", 1)[0]
    return text_value


def join_key_text(values: list[Any]) -> str:
    return json.dumps([join_match_key(value) for value in values])


def identity_json_and_hash(identity: dict[str, Any]) -> tuple[str, str]:
    raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    return raw, hashlib.sha256(raw.encode("utf-8")).hexdigest()


def to_micros(value: datetime | None) -> int | None:
    return None if value is None else (value - _EPOCH) // _MICROSECOND


def from_micros(value: int | None) -> datetime | None:
    return None if value is None else _EPOCH + timedelta(microseconds=value)


def _arrow_fields(spec: list[tuple[str, str]]) -> list[tuple[str, Any]]:
    import pyarrow as pa

    return [(name, getattr(pa, type_name)()) for name, type_name in spec]


#: The scratch tables ``insert_arrow_rows`` may write; the name goes into the SQL.
_INSERTABLE_TABLES = frozenset({"join_rows", "source_keys", "matched", "target_entities"})


def insert_arrow_rows(
    store: Any, table: str, fields: list[tuple[str, Any]], rows: list[tuple]
) -> None:
    """Insert a bounded Arrow batch into one of the fixed scratch tables."""
    import pyarrow as pa

    if table not in _INSERTABLE_TABLES:
        raise ValueError(f"unsupported relationship target table {table!r}")
    batch = pa.table(
        {
            name: pa.array([row[position] for row in rows], type=arrow_type)
            for position, (name, arrow_type) in enumerate(fields)
        }
    )
    con = store.connection
    con.register("lodge_insert_batch", batch)
    try:
        store.execute_guarded(f"INSERT INTO {table} SELECT * FROM lodge_insert_batch")
    finally:
        con.unregister("lodge_insert_batch")


JOIN_ROW_FIELDS = _arrow_fields(
    [
        ("rel_index", "int32"),
        ("ordinal", "int64"),
        ("join_key", "string"),
        ("identity_hash", "string"),
        ("identity_json", "string"),
        ("valid_from_us", "int64"),
        ("valid_to_us", "int64"),
    ]
)
SOURCE_KEY_FIELDS = _arrow_fields(
    [("rel_index", "int32"), ("row_index", "int64"), ("join_key", "string")]
)
MATCH_FIELDS = _arrow_fields(
    [
        ("rel_index", "int32"),
        ("row_index", "int64"),
        ("first_ordinal", "int64"),
        ("identity_hash", "string"),
        ("identity_json", "string"),
        ("valid_from_us", "int64"),
        ("valid_to_us", "int64"),
    ]
)
TARGET_ENTITY_FIELDS = _arrow_fields(
    [
        ("rel_index", "int32"),
        ("identity_hash", "string"),
        ("entity_id", "string"),
        ("project_id", "string"),
        ("tenant_id", "string"),
    ]
)


class RelationshipSpec:
    __slots__ = (
        "has_interval",
        "join_row_label",
        "join_source_columns",
        "join_target_columns",
        "rel",
        "rel_index",
        "source_columns",
        "target_columns",
    )

    def __init__(self, rel_index: int, rel: dict[str, Any]) -> None:
        self.rel_index = rel_index
        self.rel = rel
        self.source_columns = list(rel["source_columns"])
        self.join_source_columns = list(rel.get("join_source_columns") or [])
        self.join_target_columns = list(rel.get("join_target_columns") or [])
        self.target_columns = list(rel["target_identity_columns"])
        self.has_interval = relationship_declares_interval(rel)
        self.join_row_label = f"relationship_mappings ({rel['relationship_type']}) join row"


__all__ = [
    "JOIN_ROW_FIELDS",
    "MATCH_FIELDS",
    "RelationshipSpec",
    "SOURCE_KEY_FIELDS",
    "TARGET_ENTITY_FIELDS",
    "collapse_integral",
    "from_micros",
    "identity_json_and_hash",
    "join_key_text",
    "join_match_key",
    "to_micros",
]
