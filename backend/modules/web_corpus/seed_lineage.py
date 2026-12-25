"""Seed-lens lineage helpers for web-corpus crawl provenance."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_LINEAGE_VALUES = 20
MAX_TEXT_CHARS = 256


@dataclass(frozen=True)
class SeedUrlInput:
    url: str
    seed_kind: str | None = None
    metadata: dict[str, Any] | None = None


def normalize_seed_input(raw: str | Mapping[str, Any], *, default_seed_kind: str) -> SeedUrlInput:
    if isinstance(raw, str):
        return SeedUrlInput(url=raw, seed_kind=default_seed_kind, metadata={})
    url = raw.get("url") or raw.get("seed_url")
    if not isinstance(url, str):
        raise ValueError("seed input mapping must include url")
    seed_kind = _clean_text(raw.get("seed_kind") or raw.get("kind")) or default_seed_kind
    metadata = {
        key: value
        for key, value in raw.items()
        if key not in {"url", "seed_url", "seed_kind", "kind", "metadata"}
    }
    if "metadata" in raw and isinstance(raw["metadata"], Mapping):
        metadata.update(dict(raw["metadata"]))
    return SeedUrlInput(url=url, seed_kind=seed_kind, metadata=normalize_seed_metadata(metadata))


def parse_seed_line(raw: str) -> str | dict[str, Any] | None:
    stripped = raw.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if not stripped.startswith("{"):
        return stripped
    payload = json.loads(stripped)
    if not isinstance(payload, dict):
        raise ValueError("JSON seed line must be an object")
    return payload


def normalize_seed_metadata(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    if not raw:
        return {}
    normalized: dict[str, Any] = {}
    for key, value in raw.items():
        clean_key = _clean_text(key)
        if not clean_key:
            continue
        normalized[clean_key] = _normalize_value(value)
    return normalized


def merge_seed_metadata(
    existing: Mapping[str, Any] | None,
    incoming: Mapping[str, Any] | None,
) -> dict[str, Any]:
    merged = {
        **normalize_seed_metadata(existing),
        **normalize_seed_metadata(incoming),
    }
    seed_groups = _merge_strings(
        _metadata_seed_groups(existing),
        _metadata_seed_groups(incoming),
    )
    if seed_groups:
        merged["seed_groups"] = seed_groups
        if len(seed_groups) == 1:
            merged["seed_group"] = seed_groups[0]
        else:
            merged.pop("seed_group", None)
    subjects = _merge_subjects(_subject_entries(existing), _subject_entries(incoming))
    if subjects:
        merged["subjects"] = subjects
    return merged


def seed_lineage_payload(
    *,
    seed_id: uuid.UUID,
    seed_kind: str,
    seed_metadata: Mapping[str, Any] | None,
) -> dict[str, Any]:
    metadata = normalize_seed_metadata(seed_metadata)
    payload: dict[str, Any] = {
        "seed_ids": [str(seed_id)],
        "seed_kinds": [_clean_text(seed_kind) or "url"],
    }
    seed_groups = _metadata_seed_groups(metadata)
    if seed_groups:
        payload["seed_groups"] = seed_groups
    subjects = _subject_entries(metadata)
    if subjects:
        payload["seed_subjects"] = subjects
    return payload


def merge_lineage_into_metadata(
    metadata: Mapping[str, Any] | None,
    lineage: Mapping[str, Any],
) -> dict[str, Any]:
    payload = dict(metadata or {})
    existing = payload.get("seed_lineage")
    if not isinstance(existing, Mapping):
        existing = {}
    payload["seed_lineage"] = _merge_lineage(existing, lineage)
    return payload


def lineage_from_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    lineage = (metadata or {}).get("seed_lineage")
    if not isinstance(lineage, Mapping):
        return {}
    return {
        "seed_ids": _string_list(lineage.get("seed_ids")),
        "seed_kinds": _string_list(lineage.get("seed_kinds")),
        "seed_groups": _string_list(lineage.get("seed_groups")),
        "seed_subjects": _subject_entries(lineage.get("seed_subjects")),
        "source_url_ids": _string_list(lineage.get("source_url_ids")),
        "source_fetch_ids": _string_list(lineage.get("source_fetch_ids")),
    }


def discovery_lineage_payload(
    *,
    source_metadata: Mapping[str, Any] | None,
    source_url_id: uuid.UUID,
    source_fetch_id: uuid.UUID,
) -> dict[str, Any]:
    payload = lineage_from_metadata(source_metadata)
    payload["source_url_ids"] = [str(source_url_id)]
    payload["source_fetch_ids"] = [str(source_fetch_id)]
    return payload


def seed_groups_for_metadata(metadata: Mapping[str, Any] | None) -> tuple[str, ...]:
    return tuple(lineage_from_metadata(metadata).get("seed_groups") or ())


def normalized_seed_inputs(seed_urls: tuple[str | dict[str, Any], ...]) -> tuple[
    str | dict[str, Any],
    ...,
]:
    normalized: list[str | dict[str, Any]] = []
    for seed in seed_urls:
        if isinstance(seed, str):
            stripped = seed.strip()
            if stripped:
                normalized.append(stripped)
        elif seed.get("url") or seed.get("seed_url"):
            normalized.append(seed)
    return tuple(normalized)


def _merge_lineage(existing: Mapping[str, Any], incoming: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "seed_ids": _merge_strings(existing.get("seed_ids"), incoming.get("seed_ids")),
        "seed_kinds": _merge_strings(existing.get("seed_kinds"), incoming.get("seed_kinds")),
        "seed_groups": _merge_strings(existing.get("seed_groups"), incoming.get("seed_groups")),
        "seed_subjects": _merge_subjects(
            existing.get("seed_subjects"),
            incoming.get("seed_subjects"),
        ),
        "source_url_ids": _merge_strings(
            existing.get("source_url_ids"),
            incoming.get("source_url_ids"),
        ),
        "source_fetch_ids": _merge_strings(
            existing.get("source_fetch_ids"),
            incoming.get("source_fetch_ids"),
        ),
    }


def _subject_entries(raw: Any) -> list[dict[str, str]]:
    subjects = raw.get("subjects") if isinstance(raw, Mapping) else raw
    if subjects is None and isinstance(raw, Mapping):
        name = _clean_text(raw.get("subject_name") or raw.get("name"))
        if not name:
            return []
        subjects = [
            {
                "name": name,
                "kind": raw.get("subject_kind") or raw.get("kind"),
                "role": raw.get("role"),
                "organization": raw.get("organization"),
            }
        ]
    if isinstance(subjects, Mapping):
        subjects = [subjects]
    if not isinstance(subjects, list):
        return []
    entries: list[dict[str, str]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    for subject in subjects:
        if not isinstance(subject, Mapping):
            continue
        entry = {
            key: text
            for key in ("name", "kind", "role", "organization")
            if (text := _clean_text(subject.get(key)))
        }
        if not entry.get("name"):
            continue
        signature = tuple(sorted(entry.items()))
        if signature in seen:
            continue
        seen.add(signature)
        entries.append(entry)
        if len(entries) >= MAX_LINEAGE_VALUES:
            break
    return entries


def _metadata_seed_groups(raw: Mapping[str, Any] | None) -> list[str]:
    if not raw:
        return []
    return _merge_strings(raw.get("seed_groups"), raw.get("seed_group") or raw.get("group"))


def _merge_strings(left: Any, right: Any) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for value in [*_string_list(left), *_string_list(right)]:
        if value in seen:
            continue
        seen.add(value)
        values.append(value)
        if len(values) >= MAX_LINEAGE_VALUES:
            break
    return values


def _merge_subjects(left: Any, right: Any) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    for entry in [*_subject_entries(left), *_subject_entries(right)]:
        signature = tuple(sorted(entry.items()))
        if signature in seen:
            continue
        seen.add(signature)
        entries.append(entry)
        if len(entries) >= MAX_LINEAGE_VALUES:
            break
    return entries


def _string_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    values = raw if isinstance(raw, list) else [raw]
    result: list[str] = []
    for value in values:
        text = _clean_text(value)
        if text:
            result.append(text)
            if len(result) >= MAX_LINEAGE_VALUES:
                break
    return result


def _normalize_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        normalized_mapping: dict[str, Any] = {}
        for raw_key, raw_value in value.items():
            key = _clean_text(raw_key)
            if not key:
                continue
            normalized = _normalize_value(raw_value)
            if normalized is not None:
                normalized_mapping[key] = normalized
        return normalized_mapping
    if isinstance(value, list):
        return [
            normalized
            for item in value[:MAX_LINEAGE_VALUES]
            if (normalized := _normalize_value(item)) is not None
        ]
    return _clean_text(value)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    return text[:MAX_TEXT_CHARS]


__all__ = [
    "SeedUrlInput",
    "discovery_lineage_payload",
    "lineage_from_metadata",
    "merge_lineage_into_metadata",
    "merge_seed_metadata",
    "normalize_seed_input",
    "normalize_seed_metadata",
    "normalized_seed_inputs",
    "parse_seed_line",
    "seed_groups_for_metadata",
    "seed_lineage_payload",
]
