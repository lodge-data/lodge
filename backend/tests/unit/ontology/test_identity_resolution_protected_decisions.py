from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project


def test_protected_rejected_decision_prevents_graph_changing_auto_merge(
    db_session: Session,
    project: Project,
) -> None:
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["orcid"]
    first = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Jane Researcher",
        mention_count=2,
    )
    second = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="J. Researcher",
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
        identifier_role_config={
            "namespaces": [{"namespace": "orcid", "role": "entity_unique"}],
        },
    )
    db_session.add_all([first, second, contract])
    db_session.flush()
    for entity in (first, second):
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="author",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="0000-0001-2345-6789",
                normalized_value="0000-0001-2345-6789",
                validation_status=IDENTIFIER_CLAIM_VALID,
            )
        )
    db_session.flush()
    pair_key = ir.pair_key(first.id, second.id)
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="author",
            pair_key=pair_key,
            source_entity_id=first.id,
            candidate_entity_id=second.id,
            source_kind="hard_identifier_conflict_block",
            evidence_label="orcid",
            evidence_value="0000-0001-2345-6789",
            status=RESOLUTION_DECISION_REJECTED,
            protected=True,
            decision_note="manual cannot-link",
        )
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.run.counts["auto_merge"] == 0
    assert result.run.counts["decisions_written"] == 0
    assert result.run.counts["graph_changing_decisions"] == 0
    assert result.graph_revision is None
    decision = db_session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.project_id) == project.id,
            col(EntityResolutionDecision.entity_type_name) == "author",
            col(EntityResolutionDecision.pair_key) == pair_key,
        )
    ).one()
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True
    assert decision.resolution_run_id is None
    assert result.candidates == []
