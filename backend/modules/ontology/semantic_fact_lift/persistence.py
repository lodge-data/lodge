"""Persistence helpers for semantic fact lift projection outputs."""

from __future__ import annotations

from time import perf_counter
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.relationship_contributions.service import (
    flush_relationship_contribution_updates,
)
from backend.modules.ontology.semantic_fact_lift.summary import (
    SemanticFactLiftProjectionSummary,
    add_stage_timing,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    persist_relationship_contribution_insert_values,
    persist_relationship_insert_values,
)


def persist_semantic_fact_lift_outputs(
    session: Session,
    *,
    pending_relationship_values: list[dict[str, Any]],
    pending_contribution_values: list[dict[str, Any]],
    pending_contribution_updates: list[dict[str, Any]],
    summary: SemanticFactLiftProjectionSummary,
) -> None:
    stage_started = perf_counter()
    persist_stage_started = perf_counter()
    persist_relationship_insert_values(session, relationships=pending_relationship_values)
    add_stage_timing(
        summary,
        "persist_outputs.relationship_insert_values",
        persist_stage_started,
    )
    pending_relationship_values.clear()

    persist_stage_started = perf_counter()
    persist_relationship_contribution_insert_values(session, pending_contribution_values)
    add_stage_timing(
        summary,
        "persist_outputs.relationship_contribution_values",
        persist_stage_started,
    )
    pending_contribution_values.clear()

    persist_stage_started = perf_counter()
    flush_relationship_contribution_updates(session, pending_contribution_updates)
    add_stage_timing(
        summary,
        "persist_outputs.relationship_contribution_updates",
        persist_stage_started,
    )
    pending_contribution_updates.clear()
    add_stage_timing(summary, "persist_outputs", stage_started)
