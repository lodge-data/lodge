"""Activation lifecycle guarantees: idempotence, evidence freshness, timeline."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types import StaleRevisionEvidenceError
from backend.modules.ontology.stress_fixture import (
    STRESS_AUTHOR,
    STRESS_INSTITUTION,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    run_and_activate_resolution,
)


def _small_fixture(
    session: Session,
    project: Project,
    *,
    batch_tag: str,
    author_groups: int = 3,
) -> None:
    create_ontology_stress_fixture(
        session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag=batch_tag,
            author_groups=author_groups,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
        ),
    )


def _resolve_authors_unactivated(
    session: Session,
    project: Project,
) -> EntityGraphRevision:
    contract = session.execute(
        text(
            """
            SELECT id FROM entity_resolution_contracts
            WHERE project_id = :project_id
              AND entity_type_name = :entity_type
              AND enabled IS TRUE
            ORDER BY version DESC
            LIMIT 1
            """
        ),
        {"project_id": project.id, "entity_type": STRESS_AUTHOR},
    ).one()
    result = ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )
    assert result.graph_revision is not None
    return result.graph_revision


def _revoke_one_decision_claim(session: Session, revision: EntityGraphRevision) -> None:
    decision = session.execute(
        text(
            """
            SELECT winner_entity_id, evidence_label, evidence_value
            FROM entity_resolution_decisions
            WHERE resolution_run_id = :run_id
              AND source_kind = 'hard_identifier'
              AND winner_entity_id IS NOT NULL
            LIMIT 1
            """
        ),
        {"run_id": revision.source_run_id},
    ).one()
    session.execute(
        text(
            """
            UPDATE entity_identifier_claims
            SET revoked_at = now()
            WHERE entity_id = :entity_id
              AND namespace_name = :namespace_name
              AND normalized_value = :normalized_value
            """
        ),
        {
            "entity_id": decision.winner_entity_id,
            "namespace_name": decision.evidence_label,
            "normalized_value": decision.evidence_value,
        },
    )
    session.flush()


def _active_revision_stmt(project: Project):
    return (
        select(EntityGraphRevision)
        .where(col(EntityGraphRevision.project_id) == project.id)
        .where(col(EntityGraphRevision.status) == GRAPH_REVISION_ACTIVE)
    )


def test_reactivating_fresh_active_revision_is_noop(
    db_session: Session,
    project: Project,
) -> None:
    _small_fixture(db_session, project, batch_tag="lifecycle-noop")
    revision = _resolve_authors_unactivated(db_session, project)
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    first_activated_at = revision.activated_at
    first_timings = dict(revision.metadata_json["activation_stage_timings_sec"])

    again = ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )

    assert again.id == revision.id
    assert again.activated_at == first_activated_at
    assert again.metadata_json["activation_stage_timings_sec"] == first_timings


def test_force_reactivation_runs_full_activation(
    db_session: Session,
    project: Project,
) -> None:
    _small_fixture(db_session, project, batch_tag="lifecycle-force")
    revision = _resolve_authors_unactivated(db_session, project)
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    first_activated_at = revision.activated_at

    again = ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
        force=True,
    )

    assert again.activated_at is not None
    assert first_activated_at is not None
    assert again.activated_at != first_activated_at
    assert again.activated_at >= first_activated_at
    assert "evidence_freshness_preflight" in (
        again.metadata_json["activation_stage_timings_sec"]
    )


def test_stale_active_revision_reactivates_without_force(
    db_session: Session,
    project: Project,
) -> None:
    _small_fixture(db_session, project, batch_tag="lifecycle-stale-repair")
    revision = _resolve_authors_unactivated(db_session, project)
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    first_activated_at = revision.activated_at
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "membership_count": int(revision.metadata_json["membership_count"]) + 1,
    }
    db_session.add(revision)
    db_session.flush()

    again = ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )

    assert again.activated_at != first_activated_at


def test_activation_blocks_revoked_hard_identifier_evidence(
    db_session: Session,
    project: Project,
) -> None:
    _small_fixture(db_session, project, batch_tag="lifecycle-revoked")
    revision = _resolve_authors_unactivated(db_session, project)
    _revoke_one_decision_claim(db_session, revision)

    with pytest.raises(StaleRevisionEvidenceError, match="revoked hard-identifier evidence"):
        ir.activate_entity_graph_revision(
            db_session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
        )
    assert revision.status == GRAPH_REVISION_INACTIVE


def test_superseding_activation_stamps_deactivated_at(
    db_session: Session,
    project: Project,
) -> None:
    _small_fixture(db_session, project, batch_tag="lifecycle-timeline")
    run_and_activate_resolution(db_session, project, STRESS_AUTHOR)
    first = db_session.exec(_active_revision_stmt(project)).one()
    assert first.deactivated_at is None

    run_and_activate_resolution(db_session, project, STRESS_INSTITUTION)

    db_session.refresh(first)
    second = db_session.exec(_active_revision_stmt(project)).one()
    assert second.id != first.id
    assert first.status == GRAPH_REVISION_INACTIVE
    assert first.deactivated_at is not None
    assert second.deactivated_at is None
    assert first.activated_at is not None
    assert first.deactivated_at >= first.activated_at
