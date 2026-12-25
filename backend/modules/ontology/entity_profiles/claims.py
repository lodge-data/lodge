"""Claim, override, and public-property helpers for entity profiles."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Iterable, Mapping

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.ontology.entity_profiles.shared import (
    ACTIVE_PROVENANCE_STATUS,
    MAX_CLAIM_FINGERPRINT_PREVIEW,
    MAX_CLAIM_GROUPS,
    MAX_PROFILE_PROPERTIES,
    bounded_property_name,
    bounded_text,
    dt,
    json_safe,
    max_datetime,
    public_entity_properties,
)


def profile_properties(entity: Entity) -> dict[str, Any]:
    out = public_entity_properties(entity.properties)
    return {key: json_safe(out[key]) for key in sorted(out)[:MAX_PROFILE_PROPERTIES]}


def apply_overrides(
    generated: Mapping[str, Any],
    overrides: Mapping[str, Any],
) -> tuple[str, str, dict[str, Any], list[str]]:
    fields: list[str] = []
    display_name = str(generated.get("display_name") or "")
    summary = str(generated.get("summary") or "")
    properties = dict(generated.get("properties") or {})
    if overrides.get("display_name"):
        display_name = bounded_text(str(overrides["display_name"]), max_length=512)
        fields.append("display_name")
    if "summary" in overrides:
        summary = str(overrides.get("summary") or "")
        fields.append("summary")
    if isinstance(overrides.get("aliases"), list):
        fields.append("aliases")
    override_properties = overrides.get("properties")
    if isinstance(override_properties, Mapping):
        for key, value in override_properties.items():
            clean_key = bounded_property_name(key)
            properties[clean_key] = json_safe(value)
            fields.append(f"properties.{clean_key}")
    return display_name, summary, properties, sorted(set(fields))


def claim_groups(
    *,
    entity: Entity,
    profile_properties: Mapping[str, Any],
    property_rows: list[OntologyPropertyProvenance],
) -> list[dict[str, Any]]:
    rows_by_property: dict[str, list[OntologyPropertyProvenance]] = {}
    for row in property_rows:
        rows_by_property.setdefault(row.property_name, []).append(row)
    current_values: dict[str, Any] = {
        "canonical_name": entity.canonical_name,
        "context_summary": entity.context_summary or "",
        **dict(profile_properties),
    }
    property_names = sorted({*current_values.keys(), *rows_by_property.keys()})
    groups: list[dict[str, Any]] = []
    for property_name in property_names[:MAX_CLAIM_GROUPS]:
        rows = rows_by_property.get(property_name, [])
        active_rows = [row for row in rows if row.status == ACTIVE_PROVENANCE_STATUS]
        fingerprints = sorted({row.value_fingerprint for row in active_rows})
        latest = max_datetime([row.updated_at or row.created_at for row in rows])
        source_counter = Counter(row.source_kind for row in active_rows)
        statuses = sorted({row.status for row in rows})
        group = {
            "property_name": property_name,
            "current_value": json_safe(current_values.get(property_name)),
            "evidence_count": len(active_rows),
            "source_kinds": sorted(source_counter),
            "source_counts": dict(sorted(source_counter.items())),
            "value_fingerprints": fingerprints[:MAX_CLAIM_FINGERPRINT_PREVIEW],
            "value_fingerprint_count": len(fingerprints),
            "value_fingerprints_complete": len(fingerprints) <= MAX_CLAIM_FINGERPRINT_PREVIEW,
            # Two values asserted at once by active sources. A source's earlier
            # value is superseded (stale) when it records a new one, so a
            # value that changed over time is history, not a conflict.
            "has_conflict": len(fingerprints) > 1,
            "statuses": statuses,
            "latest_recorded_at": dt(latest),
            "confidence": max_confidence(active_rows),
        }
        groups.append(group)
    return groups


def claim_group_total_count(
    *,
    entity: Entity,
    profile_properties: Mapping[str, Any],
    property_rows: list[OntologyPropertyProvenance],
) -> int:
    names = {
        "canonical_name",
        "context_summary",
        *profile_properties,
        *(row.property_name for row in property_rows),
    }
    return len(names)


def profile_provenance_metadata(
    *,
    entity: Entity,
    profile_properties: Mapping[str, Any],
    property_rows: list[OntologyPropertyProvenance],
) -> dict[str, Any]:
    """Return exact totals paired with the bounded profile previews."""

    claim_total = claim_group_total_count(
        entity=entity,
        profile_properties=profile_properties,
        property_rows=property_rows,
    )
    property_total = len(public_entity_properties(entity.properties))
    return {
        "claim_group_total_count": claim_total,
        "claim_groups_complete": claim_total <= MAX_CLAIM_GROUPS,
        "property_total_count": property_total,
        "properties_complete": property_total <= MAX_PROFILE_PROPERTIES,
        "property_summaries": property_provenance_summaries(property_rows),
    }


def property_provenance_summaries(
    property_rows: Iterable[OntologyPropertyProvenance],
) -> dict[str, dict[str, Any]]:
    """Return exact per-property provenance totals for bounded read paths.

    ``claim_groups`` is intentionally a display preview and may contain only
    the first 200 property names.  These summaries are the compact, complete
    counter-part: they retain counts and distinct-value cardinality without
    copying evidence payloads, so a provenance page can avoid rescanning a
    large append-only history while preserving exact metadata.
    """

    grouped: dict[str, list[OntologyPropertyProvenance]] = {}
    for row in property_rows:
        grouped.setdefault(row.property_name, []).append(row)
    return {
        property_name: {
            "property_name": property_name,
            "evidence_count": len(rows),
            "source_kinds": sorted({row.source_kind for row in rows}),
            # Only what sources assert now: a superseded row (an earlier
            # value of the same source, or a step in a value's history) is
            # history, not a second source disagreeing. Same rule as
            # ``claim_groups``.
            "has_conflict": len(
                {row.value_fingerprint for row in rows if row.status == ACTIVE_PROVENANCE_STATUS}
            )
            > 1,
            "statuses": sorted({row.status for row in rows}),
            "latest_recorded_at": max(row.created_at for row in rows).isoformat(),
        }
        for property_name, rows in grouped.items()
    }


def override_updated_at(overrides: Mapping[str, Any]) -> datetime | None:
    raw = overrides.get("updated_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def max_confidence(rows: Iterable[OntologyPropertyProvenance]) -> float | None:
    values = [float(row.confidence) for row in rows if row.confidence is not None]
    return max(values) if values else None


def visible_claim_groups(
    claim_groups: Iterable[Mapping[str, Any]],
    public_properties: Mapping[str, Any],
    *,
    redact_context_summary: bool = False,
) -> list[dict[str, Any]]:
    """Claim groups of the properties the caller receives, carrying those values.

    A withheld property is absent from ``public_properties``, so its group is
    dropped with it; ``redact_context_summary`` blanks the summary's group when
    the summary may quote a withheld value.
    """
    visible_names = {"canonical_name", "context_summary", *public_properties.keys()}
    out: list[dict[str, Any]] = []
    for raw_group in claim_groups:
        property_name = str(raw_group.get("property_name") or "")
        if property_name not in visible_names:
            continue
        group = dict(raw_group)
        if property_name in public_properties:
            group["current_value"] = json_safe(public_properties[property_name])
        if property_name == "context_summary" and redact_context_summary:
            group["current_value"] = ""
            group["value_fingerprints"] = []
            group["has_conflict"] = False
            group["confidence"] = None
        out.append(group)
    return out
