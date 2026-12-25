"""Migration 0800 protects people's rejections, not insufficient-context closures."""

from __future__ import annotations

import importlib

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.multi_outcome_import.planning import (
    INSUFFICIENT_CONTEXT_NOTE_MARKER,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import make_entity

_MIGRATION = importlib.import_module(
    "backend.migrations.versions.0800_human_resolution_decision_guard"
)


def _unprotected_rejection(
    session: Session,
    project: Project,
    name: str,
    *,
    disposition: str | None,
    note: str | None,
) -> EntityResolutionDecision:
    left = make_entity(session, project, f"{name} A")
    right = make_entity(session, project, f"{name} B")
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=":".join(sorted([str(left.id), str(right.id)])),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="migration_0800_test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_REJECTED,
        protected=False,
        resolution_disposition=disposition,
        decision_note=note,
    )
    session.add(decision)
    session.flush()
    return decision


def test_the_backfill_marker_is_the_planners() -> None:
    assert _MIGRATION.INSUFFICIENT_CONTEXT_NOTE_MARKER == INSUFFICIENT_CONTEXT_NOTE_MARKER


def test_the_backfill_protects_people_but_not_insufficient_context_closures(
    db_session: Session,
    project: Project,
) -> None:
    person = _unprotected_rejection(
        db_session, project, "Person", disposition="manual", note="different birth years"
    )
    corrected = _unprotected_rejection(
        db_session, project, "Corrected", disposition="corrected", note=None
    )
    sparse = _unprotected_rejection(
        db_session,
        project,
        "Sparse",
        disposition="confirmed",
        note=f"package=m3; import b1; sparse; {INSUFFICIENT_CONTEXT_NOTE_MARKER}",
    )
    legacy = _unprotected_rejection(db_session, project, "Legacy", disposition=None, note=None)

    db_session.execute(text(_MIGRATION.PROTECT_HUMAN_REJECTIONS_SQL))
    for decision in (person, corrected, sparse, legacy):
        db_session.refresh(decision)

    assert person.protected is True
    assert corrected.protected is True
    assert sparse.protected is False
    assert legacy.protected is False
