from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError


def test_revision_compile_rejects_stale_hard_identifier_decision(
    db_session: Session,
    project: Project,
) -> None:
    winner = _entity(project, name="SELECT trial A")
    retired = _entity(project, name="SELECT trial stale duplicate")
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([winner, retired, contract])
    db_session.flush()
    _identifier_claim(
        db_session,
        project=project,
        entity=winner,
        normalized_value="nct01234567",
    )
    _identifier_claim(
        db_session,
        project=project,
        entity=retired,
        normalized_value="nct99999999",
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
        counts={"auto_merge": 1},
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="clinical_trial",
            pair_key=ir.pair_key(winner.id, retired.id),
            source_entity_id=winner.id,
            candidate_entity_id=retired.id,
            source_kind="hard_identifier",
            evidence_label="nct_id",
            evidence_value="nct01234567",
            status="accepted",
            protected=True,
            resolution_run_id=run.id,
            winner_entity_id=winner.id,
            retired_entity_id=retired.id,
            decided_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    with pytest.raises(
        IdentityResolutionError,
        match="cannot compile stale hard-identifier decisions",
    ):
        ir.create_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_kind="resolution_run",
            source_run_id=run.id,
        )
    revisions = db_session.exec(
        select(EntityGraphRevision).where(
            col(EntityGraphRevision.project_id) == project.id
        )
    ).all()
    assert revisions == []


def test_revision_compile_allows_applied_hard_identifier_merge(
    db_session: Session,
    project: Project,
) -> None:
    """After the accepted merge is APPLIED the victim row is hard-deleted and
    its claims are SET NULL'd; the staleness check must then rest on the
    winner's claim alone (regression: the retired-side branch false-staled
    every applied hard-identifier merge on later compiles)."""
    winner = _entity(project, name="SELECT trial applied A")
    retired = _entity(project, name="SELECT trial applied duplicate")
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([winner, retired, contract])
    db_session.flush()
    _identifier_claim(
        db_session,
        project=project,
        entity=winner,
        normalized_value="nct07777777",
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
        counts={"auto_merge": 1},
    )
    db_session.add(run)
    db_session.flush()
    retired_id = retired.id
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="clinical_trial",
            pair_key=ir.pair_key(winner.id, retired_id),
            source_entity_id=winner.id,
            candidate_entity_id=None,
            source_kind="hard_identifier",
            evidence_label="nct_id",
            evidence_value="nct07777777",
            status="accepted",
            protected=True,
            resolution_run_id=run.id,
            winner_entity_id=winner.id,
            retired_entity_id=retired_id,
            decided_at=datetime.now(timezone.utc),
        )
    )
    # the applied merge hard-deletes the victim
    db_session.delete(retired)
    db_session.commit()

    revision = ir.create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="resolution_run",
        source_run_id=run.id,
    )
    assert revision is not None


def _entity(project: Project, *, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name=name,
        mention_count=1,
    )


def _identifier_claim(
    session: Session,
    *,
    project: Project,
    entity: Entity,
    normalized_value: str,
) -> None:
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(session, tenant_id=project.tenant_id)
    }["nct_id"]
    session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name=entity.entity_type,
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value=normalized_value,
            normalized_value=normalized_value,
            validation_status=IDENTIFIER_CLAIM_VALID,
        )
    )
