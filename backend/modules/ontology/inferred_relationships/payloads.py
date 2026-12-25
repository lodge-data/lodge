"""Parsing, evidence rendering, and prompt helpers for relationship inference."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from backend.core.ontology.extraction.parsing import extract_json_text
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.inferred_relationships.contracts import (
    DEFAULT_PROFILE_PROPERTY_LIMIT,
    MAX_EVIDENCE_CHARS,
    MAX_PROMPT_CONTEXT_CHARS,
    MAX_RATIONALE_CHARS,
    InvalidRelationshipInferenceOutput,
    RelationshipInferenceCandidate,
    RelationshipInferenceResult,
)


def parse_relationship_inference_output(
    raw: str | Mapping[str, Any],
) -> RelationshipInferenceResult:
    """Parse and validate model output for relationship inference."""

    if isinstance(raw, Mapping):
        payload = dict(raw)
    else:
        try:
            payload = json.loads(extract_json_text(raw))
        except Exception as exc:
            raise InvalidRelationshipInferenceOutput("model output was not valid JSON") from exc
    if not isinstance(payload.get("relationship_exists"), bool):
        raise InvalidRelationshipInferenceOutput("relationship_exists must be a boolean")
    raw_confidence = payload.get("confidence")
    if raw_confidence is None:
        raise InvalidRelationshipInferenceOutput("confidence must be a number")
    try:
        confidence = float(raw_confidence)
    except (TypeError, ValueError) as exc:
        raise InvalidRelationshipInferenceOutput("confidence must be a number") from exc
    if not 0.0 <= confidence <= 1.0:
        raise InvalidRelationshipInferenceOutput("confidence must be between 0 and 1")
    rationale = str(payload.get("rationale") or "").strip()
    if not rationale:
        raise InvalidRelationshipInferenceOutput("rationale must be nonempty")
    evidence_summary = str(payload.get("evidence_summary") or "").strip() or None
    properties = payload.get("properties") or {}
    if not isinstance(properties, Mapping):
        raise InvalidRelationshipInferenceOutput("properties must be an object")
    return RelationshipInferenceResult(
        relationship_exists=bool(payload["relationship_exists"]),
        confidence=confidence,
        rationale=rationale[:MAX_RATIONALE_CHARS],
        evidence_summary=(evidence_summary[:MAX_EVIDENCE_CHARS] if evidence_summary else None),
        properties=json_safe(dict(properties)),
    )


def relationship_evidence(
    *,
    from_entity: Entity,
    to_entity: Entity,
    from_profile: EntityProfile,
    to_profile: EntityProfile,
    relationship_type: RelationshipTypeDefinition,
    policy: Mapping[str, Any],
) -> tuple[str, dict[str, Any]]:
    evidence_properties = [str(item) for item in policy.get("evidence_properties") or []]
    if not evidence_properties:
        evidence_properties = default_evidence_properties(from_profile, to_profile)
    if not evidence_properties:
        evidence_properties = ["canonical_name"]
    relationship_label = relationship_type.display_name or relationship_type.name
    summary_parts = [
        f"{relationship_label}: {from_profile.display_name} -> {to_profile.display_name}.",
        profile_evidence_text("Source", from_entity, from_profile, evidence_properties),
        profile_evidence_text("Target", to_entity, to_profile, evidence_properties),
    ]
    summary = " ".join(part for part in summary_parts if part).strip()
    return summary[:MAX_EVIDENCE_CHARS], {
        "properties": evidence_properties,
    }


def default_evidence_properties(
    from_profile: EntityProfile,
    to_profile: EntityProfile,
) -> list[str]:
    names: list[str] = []
    for profile in (from_profile, to_profile):
        for key, value in (profile.profile_properties or {}).items():
            if value in (None, ""):
                continue
            if key not in names:
                names.append(str(key))
            if len(names) >= DEFAULT_PROFILE_PROPERTY_LIMIT:
                return names
    return names


def entity_payload(entity: Entity, profile: EntityProfile) -> dict[str, Any]:
    return {
        "entity_id": str(entity.id),
        "entity_type": entity.entity_type,
        "display_name": profile.display_name,
        "summary": profile.summary,
        "properties": json_safe(profile.profile_properties or {}),
        "source_counts": json_safe(profile.source_counts or {}),
    }


def profile_evidence_text(
    label: str,
    entity: Entity,
    profile: EntityProfile,
    evidence_properties: Sequence[str],
) -> str:
    values: list[str] = []
    for key in evidence_properties:
        if key == "canonical_name":
            raw_value: Any = entity.canonical_name
        elif key == "entity_type":
            raw_value = entity.entity_type
        else:
            raw_value = (profile.profile_properties or {}).get(key)
        rendered = compact_evidence_value(raw_value)
        if rendered:
            values.append(f"{key.replace('_', ' ')}: {rendered}")
        if len(values) >= DEFAULT_PROFILE_PROPERTY_LIMIT:
            break
    if values:
        return f"{label} {profile.display_name} ({'; '.join(values)})."
    return f"{label} {profile.display_name}."


def compact_evidence_value(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, bool | int | float):
        return str(value)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        rendered_items = [compact_evidence_value(item) for item in value]
        return ", ".join(item for item in rendered_items if item)
    if isinstance(value, Mapping):
        parts = []
        for key, item in value.items():
            rendered = compact_evidence_value(item)
            if rendered:
                parts.append(f"{str(key).replace('_', ' ')}: {rendered}")
            if len(parts) >= DEFAULT_PROFILE_PROPERTY_LIMIT:
                break
        return "; ".join(parts)
    return str(value)


def candidate_prompt(candidate: RelationshipInferenceCandidate) -> str:
    policy = dict(candidate.policy)
    instructions = str(policy.get("instructions") or "").strip()
    payload = {
        "relationship": {
            "name": candidate.relationship_type.name,
            "display_name": candidate.relationship_type.display_name,
            "description": candidate.relationship_type.description,
            "from_entity_type": candidate.relationship_type.from_entity_type,
            "to_entity_type": candidate.relationship_type.to_entity_type,
        },
        "from_entity": entity_payload(candidate.from_entity, candidate.from_profile),
        "to_entity": entity_payload(candidate.to_entity, candidate.to_profile),
        "evidence_summary": candidate.evidence_summary,
        "instructions": instructions,
    }
    context = json.dumps(payload, default=str, sort_keys=True)
    if len(context) > MAX_PROMPT_CONTEXT_CHARS:
        context = context[:MAX_PROMPT_CONTEXT_CHARS]
    return (
        "Decide whether the relationship exists between these two canonical "
        "entities. Return JSON only with this schema: "
        '{"relationship_exists": boolean, "confidence": number between 0 and 1, '
        '"rationale": string, "evidence_summary": string, "properties": object}. '
        "The evidence_summary is shown directly to reviewers. Make it a concise "
        "human-readable explanation of the source facts supporting the relationship, "
        "not JSON. Use properties only for facts supported by the provided evidence.\n\n"
        f"{context}"
    )


def review_evidence_summary(
    *,
    candidate: RelationshipInferenceCandidate,
    inference: RelationshipInferenceResult,
) -> str:
    evidence = (inference.evidence_summary or inference.rationale or "").strip()
    if evidence and not looks_like_json(evidence):
        return evidence[:MAX_EVIDENCE_CHARS]
    relationship_label = (
        candidate.relationship_type.display_name or candidate.relationship_type.name
    )
    fallback = (
        f"{relationship_label}: {candidate.from_profile.display_name} -> "
        f"{candidate.to_profile.display_name}. {inference.rationale}"
    ).strip()
    return fallback[:MAX_EVIDENCE_CHARS]


def looks_like_json(value: str) -> bool:
    text = value.strip()
    if not text or text[0] not in "{[":
        return False
    try:
        json.loads(text)
    except Exception:
        return False
    return True


def json_safe(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except TypeError:
        if isinstance(value, Mapping):
            return {str(k): json_safe(v) for k, v in value.items()}
        if isinstance(value, list):
            return [json_safe(item) for item in value]
        return str(value)


__all__ = [
    "candidate_prompt",
    "entity_payload",
    "json_safe",
    "parse_relationship_inference_output",
    "relationship_evidence",
    "review_evidence_summary",
]
