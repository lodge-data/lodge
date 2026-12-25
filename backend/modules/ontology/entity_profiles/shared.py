"""Shared constants and primitives for entity profile materialization."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, Mapping

from backend.core.ontology.registry.reserved_properties import is_reserved_property

PROFILE_FRESH = "fresh"
PROFILE_STALE = "stale"
PROFILE_MISSING = "missing"
PROFILE_MATERIALIZER_ID = "entity_profile_materializer"
PROFILE_SUMMARY_GENERATOR_VERSION = "llm_profile_summary_v1"
DETERMINISTIC_PROFILE_SUMMARY_GENERATOR_VERSION = "deterministic_profile_summary_v1"
ACTIVE_PROVENANCE_STATUS = "active"
MAX_SUMMARY_LENGTH = 4000
MAX_PROFILE_PROPERTIES = 200
MAX_CLAIM_GROUPS = 200
MAX_CLAIM_FINGERPRINT_PREVIEW = 32
PROFILE_BULK_BATCH_SIZE = 1000
PROFILE_NOT_PROVIDED = object()
PROFILE_SOURCE_FINGERPRINT_V3_VERSION = "profile-source-v3"


@dataclass(frozen=True)
class EntityProfileMaterializationSummary:
    """Counts from a profile materialization pass."""

    profiles_materialized: int
    profiles_refreshed: int
    profiles_reused: int
    missing_entities: int = 0


def public_entity_properties(properties: Any) -> dict[str, Any]:
    if not isinstance(properties, Mapping):
        return {}
    return {str(key): value for key, value in properties.items() if not is_reserved_property(key)}


def bounded_property_name(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("profile property names must not be empty")
    if is_reserved_property(text):
        raise ValueError(f"{text!r} is reserved for Lodge")
    if len(text) > 256:
        raise ValueError("profile property names must be at most 256 characters")
    return text


def bounded_text(value: str, *, max_length: int) -> str:
    return value.strip()[:max_length]


def max_datetime(values: Iterable[datetime | None]) -> datetime | None:
    concrete = [value for value in values if value is not None]
    return max(concrete, key=datetime_sort_key) if concrete else None


def datetime_sort_key(value: datetime) -> float:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def profile_source_v3_fingerprint(payload: Mapping[str, Any]) -> str:
    """Hash profile source sections with a parallelizable fixed-size checksum.

    Each item is hashed once with SHA-512 and its two 256-bit halves are
    XOR-reduced.  The stable row ID inside each item and section count preserve
    identity and cardinality without forcing a 6M-row ordering sort.
    PostgreSQL can perform the XOR reduction in native C
    aggregates instead of invoking a Python or PL/pgSQL transition per row.
    """

    sections = (
        payload.get("entity", {}),
        *(
            payload.get(name, [])
            for name in (
                "property_provenance",
                "tabular_contributions",
                "document_contributions",
                "source_contributions",
            )
        ),
    )
    section_states: list[bytes] = []
    for section in sections:
        items = section if isinstance(section, list) else [section]
        xor_left = 0
        xor_right = 0
        for item in items:
            item_text = json.dumps(json_safe(item), sort_keys=True, separators=(",", ":"))
            item_digest = hashlib.sha512(
                (
                    f"{PROFILE_SOURCE_FINGERPRINT_V3_VERSION}:item:".encode("utf-8")
                    + item_text.encode("utf-8")
                )
            ).digest()
            xor_left ^= int.from_bytes(item_digest[:32])
            xor_right ^= int.from_bytes(item_digest[32:])
        section_input = (
            f"{PROFILE_SOURCE_FINGERPRINT_V3_VERSION}:section:{len(items)}:a:"
            f"{xor_left:0256b}:b:{xor_right:0256b}"
        )
        section_states.append(hashlib.sha256(section_input.encode("utf-8")).digest())
    return hashlib.sha256(
        PROFILE_SOURCE_FINGERPRINT_V3_VERSION.encode("utf-8") + b"".join(section_states)
    ).hexdigest()


def json_safe(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set):
        return [json_safe(item) for item in value]
    return value
