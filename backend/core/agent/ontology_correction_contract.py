"""Tool contract for governed ontology corrections."""

from __future__ import annotations

from typing import Any

from backend.core.agent import ontology_relationship_merge
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.tool_previews import render_value


def correction_schema(tool_name: str) -> dict[str, Any]:
    """Return the static input schema for the ontology correction tool."""

    evidence = {
        "type": "string",
        "maxLength": 4000,
        "description": "Concrete evidence proving this correction is valid.",
    }
    return {
        "name": tool_name,
        "description": (
            "Correct existing ontology records by stable UUID after inspecting "
            "them with query_project_sql/query_network. Supports reviewed "
            "profile property patches, relationship upserts, exact native "
            "time-series observation deletions, same-type entity merges, and "
            "exact duplicate relationship merges. Every item "
            "requires concrete evidence; the call is "
            "project/tenant scoped, atomic, provenance-backed, and refreshes "
            "the graph projection. Never merge entities merely because their "
            "labels are similar: prove shared identity first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "profile_patches": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": [
                            "entity_id",
                            "property_name",
                            "value",
                            "evidence",
                        ],
                        "properties": {
                            "entity_id": {"type": "string"},
                            "property_name": {
                                "type": "string",
                                "description": (
                                    "A property key, or display_name/summary for "
                                    "the entity profile. A property marked temporal "
                                    "on the type is refused here: write its dated "
                                    "values with time_series_observations."
                                ),
                            },
                            "value": {},
                            "evidence": evidence,
                            "correction": {
                                "type": "boolean",
                                "description": (
                                    "true when the value fixes a mistake in the "
                                    "value it replaces. Replacing a different value "
                                    "is refused without it: a fact that changed over "
                                    "time is not a correction; make the property "
                                    "temporal and write the new value dated with "
                                    "time_series_observations so the old one is kept."
                                ),
                            },
                        },
                    },
                },
                "relationship_upserts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": [
                            "from_entity_id",
                            "to_entity_id",
                            "type",
                            "evidence",
                        ],
                        "properties": {
                            "from_entity_id": {"type": "string"},
                            "to_entity_id": {"type": "string"},
                            "type": {"type": "string"},
                            "properties": {"type": "object"},
                            "valid_from": {
                                "type": "string",
                                "description": "ISO date/datetime or four-digit year.",
                            },
                            "valid_to": {
                                "type": "string",
                                "description": "ISO date/datetime or four-digit year.",
                            },
                            "distinct_valid_from": {
                                "type": "boolean",
                                "description": (
                                    "Use true when repeated intervals for the same entity pair "
                                    "are separate relationship facts. Requires valid_from."
                                ),
                            },
                            "evidence": evidence,
                        },
                    },
                },
                "time_series_observations": {
                    "type": "array",
                    "maxItems": 400,
                    "description": (
                        "Sparse native observations for existing entities. Use this for a few "
                        "observations; use a time-series DataTable mapping for bulk or "
                        "streaming data."
                    ),
                    "items": {
                        "type": "object",
                        "required": [
                            "entity_id",
                            "property_name",
                            "observed_at",
                            "value",
                            "value_type",
                            "evidence",
                        ],
                        "properties": {
                            "entity_id": {"type": "string"},
                            "property_name": {"type": "string"},
                            "observed_at": {
                                "type": "string",
                                "description": "ISO datetime for when this assertion was observed.",
                            },
                            "valid_from": {
                                "type": "string",
                                "description": (
                                    "Optional ISO datetime when the value began to hold."
                                ),
                            },
                            "valid_to": {
                                "type": "string",
                                "description": (
                                    "Optional ISO datetime when the value stopped holding; "
                                    "requires valid_from."
                                ),
                            },
                            "value": {},
                            "value_type": {
                                "type": "string",
                                "enum": ["number", "string", "boolean", "datetime"],
                            },
                            "source_locator": {"type": "object"},
                            "idempotency_key": {"type": "string"},
                            "evidence": evidence,
                        },
                    },
                },
                "observation_deletions": {
                    "type": "array",
                    "maxItems": 400,
                    "description": (
                        "Delete exact native observations by observation_id after verifying "
                        "the entity and property. This is destructive and requires evidence."
                    ),
                    "items": {
                        "type": "object",
                        "required": [
                            "observation_id",
                            "entity_id",
                            "property_name",
                            "evidence",
                        ],
                        "properties": {
                            "observation_id": {"type": "string"},
                            "entity_id": {"type": "string"},
                            "property_name": {"type": "string"},
                            "evidence": evidence,
                        },
                    },
                },
                "entity_merges": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": [
                            "keeper_entity_id",
                            "victim_entity_id",
                            "evidence",
                        ],
                        "properties": {
                            "keeper_entity_id": {"type": "string"},
                            "victim_entity_id": {"type": "string"},
                            "evidence": evidence,
                        },
                    },
                },
                "relationship_merges": (
                    ontology_relationship_merge.relationship_merge_schema(evidence)
                ),
            },
        },
    }


def correction_preview(tool_input: dict[str, Any]) -> ToolPreview:
    """Break the batch out by operation for operator approval."""
    merges = _as_list(tool_input.get("entity_merges"))
    patches = _as_list(tool_input.get("profile_patches"))
    upserts = _as_list(tool_input.get("relationship_upserts"))
    observations = _as_list(tool_input.get("time_series_observations"))
    observation_deletions = _as_list(tool_input.get("observation_deletions"))

    parts = []
    if merges:
        parts.append(f"{len(merges)} entity merge{'' if len(merges) == 1 else 's'}")
    if patches:
        parts.append(f"{len(patches)} property patch{'' if len(patches) == 1 else 'es'}")
    if upserts:
        plural = "" if len(upserts) == 1 else "s"
        parts.append(f"{len(upserts)} relationship upsert{plural}")
    if observations:
        plural = "" if len(observations) == 1 else "s"
        parts.append(f"{len(observations)} time-series observation{plural}")

    details: list[tuple[str, str]] = []
    if merges:
        details.append(("merges", render_value(merges)))
    if patches:
        details.append(("patches", render_value(patches)))
    if upserts:
        details.append(("relationships", render_value(upserts)))
    if observations:
        details.append(("observations", render_value(observations)))
    if observation_deletions:
        plural = "" if len(observation_deletions) == 1 else "s"
        parts.append(f"{len(observation_deletions)} time-series observation deletion{plural}")
        details.append(("observation deletions", render_value(observation_deletions)))

    return ToolPreview(
        summary=(
            f"Correct ontology records: {', '.join(parts)}"
            if parts
            else "Correct ontology records (empty batch)"
        ),
        subject="ontology:correct",
        details=details,
        # Merges and deletions are not reversible through this tool.
        reversible=not merges and not observation_deletions,
    )


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []
