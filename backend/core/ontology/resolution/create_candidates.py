"""Create-time candidate review planning for entity resolution commits."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from backend.core.ontology.agents.candidates import comparable_types_or_none
from backend.core.ontology.agents.semantic import _candidate_trace, _direct_live_entity_candidates
from backend.core.ontology.resolution.support import (
    _SEMANTIC_CREATE_REVIEW_THRESHOLD,
    _filter_live_semantic_candidates,
    _unique_person_last_name_candidate,
)


@dataclass(frozen=True)
class CreateResolutionReviewPlan:
    candidate_uuid: uuid.UUID | None
    candidate_reason: str | None
    candidate_traces: list[dict[str, Any]]
    semantic_error: str | None
    semantic_count: int
    direct_count: int


def plan_create_resolution_review(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    entity_name: str,
    semantic_candidates: list[dict[str, Any]],
    semantic_error: str | None,
) -> CreateResolutionReviewPlan:
    comparable_types = comparable_types_or_none(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
    )
    direct_matches = _direct_live_entity_candidates(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        entity_name=entity_name,
        limit=5,
        comparable_types=comparable_types,
    )
    candidate_traces = [_candidate_trace(match, source="direct") for match in direct_matches]
    candidate_uuid: uuid.UUID | None = None
    candidate_reason: str | None = None
    exact_matches = [
        match
        for match in direct_matches
        if (match.get("metadata") or {}).get("match_kind") == "direct_name_or_alias"
    ]
    variant_matches = [
        match
        for match in direct_matches
        if (match.get("metadata") or {}).get("match_kind") == "direct_name_variant"
    ]
    selected_match = exact_matches[0] if exact_matches else None
    if selected_match is None and len(variant_matches) == 1:
        selected_match = variant_matches[0]
    if selected_match is not None:
        candidate_uuid = uuid.UUID(str(selected_match["entity_id"]))
        match_kind = (selected_match.get("metadata") or {}).get("match_kind")
        match_label = (
            "Exact live registry match"
            if match_kind == "direct_name_or_alias"
            else "Conservative live registry name variant"
        )
        candidate_reason = f"{match_label} exists; resolution review is required before merge."
    elif entity_type == "person":
        surname_match_id = _unique_person_last_name_candidate(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_name=entity_name,
        )
        if surname_match_id is not None:
            candidate_uuid = surname_match_id
            candidate_reason = (
                "Unique live person with this last name exists; "
                "resolution review is required before merge."
            )

    semantic_count = 0
    if candidate_uuid is None:
        semantic_matches = _filter_live_semantic_candidates(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type=entity_type,
            candidates=semantic_candidates,
            comparable_types=comparable_types,
        )
        semantic_count = len(semantic_matches)
        semantic_traces = [
            _candidate_trace(match, source="semantic_commit") for match in semantic_matches
        ]
        selected_semantic_match = next(
            (
                match
                for match in semantic_matches
                if float(match.get("score") or 0.0) >= _SEMANTIC_CREATE_REVIEW_THRESHOLD
            ),
            None,
        )
        if selected_semantic_match is not None:
            candidate_uuid = uuid.UUID(str(selected_semantic_match["entity_id"]))
            candidate_reason = (
                "Live registry semantic candidate exists; resolution review "
                "is required before merge."
            )
        if semantic_traces:
            candidate_traces = [
                _candidate_trace(match, source="direct") for match in direct_matches
            ] + semantic_traces

    return CreateResolutionReviewPlan(
        candidate_uuid=candidate_uuid,
        candidate_reason=candidate_reason,
        candidate_traces=candidate_traces,
        semantic_error=semantic_error,
        semantic_count=semantic_count,
        direct_count=len(direct_matches),
    )


__all__ = ["CreateResolutionReviewPlan", "plan_create_resolution_review"]
