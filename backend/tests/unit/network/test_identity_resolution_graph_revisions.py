import uuid
from datetime import datetime, timezone

from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    IDENTIFIER_CLAIM_VALID,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.read_model_entities import active_entity_counts_by_type
from backend.tests.support.acting_person import acting_as


def test_hard_id_resolution_creates_inactive_revision_and_archives_merged_entity(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="SELECT trial A",
        mention_count=3,
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="SELECT trial duplicate",
        mention_count=1,
    )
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
    db_session.add_all([left, right, contract])
    db_session.flush()
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="nct_id",
        entity_type_name="clinical_trial",
        normalized_value="nct01234567",
        entities=[left, right],
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )
    assert result.graph_revision is not None
    assert result.graph_revision.status == GRAPH_REVISION_INACTIVE
    decision = db_session.exec(select(EntityResolutionDecision)).one()
    assert decision.status == "accepted"
    assert decision.source_entity_snapshot["canonical_name"] == "SELECT trial A"
    assert decision.candidate_entity_snapshot["canonical_name"] == "SELECT trial duplicate"
    db_session.refresh(left)
    db_session.refresh(right)
    assert left.archived_at is None
    assert right.archived_at is None
    db_session.refresh(project)
    baseline_revision_id = project.active_entity_graph_revision_id
    assert baseline_revision_id is not None

    memberships = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == result.graph_revision.id
        )
    ).all()
    assert len(memberships) == 1
    merged = [row for row in memberships if row.membership_status == "merged"]
    assert len(merged) == 1
    assert merged[0].canonical_entity_id == left.id
    assert merged[0].member_entity_id == right.id

    activated = ir.activate_entity_graph_revision(
        db_session,
        revision_id=result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    assert activated.status == "active"
    db_session.flush()
    db_session.refresh(right)
    assert right.archived_at is not None
    assert _active_count(db_session, project, "clinical_trial") == 1
    right_updated_at = right.updated_at

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.refresh(right)
    assert right.archived_at is not None
    assert right.updated_at == right_updated_at

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=baseline_revision_id,
        tenant_id=project.tenant_id,
    )
    db_session.flush()
    db_session.refresh(right)
    assert right.archived_at is None
    assert _active_count(db_session, project, "clinical_trial") == 2


def test_sequential_resolution_revisions_store_delta_memberships(
    db_session: Session,
    project: Project,
) -> None:
    alpha_winner = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="alpha_person",
        canonical_name="Alpha Winner",
        mention_count=2,
    )
    alpha_retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="alpha_person",
        canonical_name="Alpha Retired",
        mention_count=1,
    )
    beta_winner = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="beta_org",
        canonical_name="Beta Winner",
        mention_count=2,
    )
    beta_retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="beta_org",
        canonical_name="Beta Retired",
        mention_count=1,
    )
    alpha_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="alpha_person",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["orcid"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    beta_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="beta_org",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["ror_id"],
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )
    db_session.add_all(
        [
            alpha_winner,
            alpha_retired,
            beta_winner,
            beta_retired,
            alpha_contract,
            beta_contract,
        ]
    )
    db_session.flush()
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="orcid",
        entity_type_name="alpha_person",
        normalized_value="0000-0002-1825-0097",
        entities=[alpha_winner, alpha_retired],
    )
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="ror_id",
        entity_type_name="beta_org",
        normalized_value="https://ror.org/03yrm5c26",
        entities=[beta_winner, beta_retired],
    )
    db_session.commit()

    alpha_result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=alpha_contract.id,
        apply_auto_merge=True,
    )
    assert alpha_result.graph_revision is not None
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=alpha_result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.refresh(alpha_retired)

    beta_result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=beta_contract.id,
        apply_auto_merge=True,
    )
    assert beta_result.graph_revision is not None
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=beta_result.graph_revision.id,
        tenant_id=project.tenant_id,
    )

    alpha_rows = db_session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id))).where(
            col(EntityGraphRevisionMembership.revision_id) == alpha_result.graph_revision.id
        )
    ).one()
    beta_rows = db_session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id))).where(
            col(EntityGraphRevisionMembership.revision_id) == beta_result.graph_revision.id
        )
    ).one()
    assert int(alpha_rows or 0) == 1
    assert int(beta_rows or 0) == 1
    assert beta_result.graph_revision.parent_revision_id == alpha_result.graph_revision.id
    assert beta_result.graph_revision.metadata_json["membership_count"] == 4

    archived_count = db_session.exec(
        select(func.count(col(Entity.id))).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).one()
    assert int(archived_count or 0) == 2
    assert _active_count(db_session, project, "alpha_person") == 1
    assert _active_count(db_session, project, "beta_org") == 1
    db_session.refresh(alpha_retired)
    assert alpha_retired.archived_at is not None

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=alpha_result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    rollback_archived_count = db_session.exec(
        select(func.count(col(Entity.id))).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).one()
    assert int(rollback_archived_count or 0) == 1
    assert _active_count(db_session, project, "alpha_person") == 1
    assert _active_count(db_session, project, "beta_org") == 2


def test_proposed_auto_merge_run_does_not_compile_unchanged_revision(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="STEP trial A",
        mention_count=3,
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="STEP trial duplicate",
        mention_count=1,
    )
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
    db_session.add_all([left, right, contract])
    db_session.flush()
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="nct_id",
        entity_type_name="clinical_trial",
        normalized_value="nct01234567",
        entities=[left, right],
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=False,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["graph_changing_decisions"] == 0
    assert result.graph_revision is None
    assert result.run.metadata_json["graph_revision_id"] is None


def test_deterministic_resolution_uses_grouped_claims_without_loading_all_entities(
    db_session: Session,
    project: Project,
) -> None:
    import backend.modules.ontology.identity_resolution.runs.runs as identity_resolution_runs

    total_entities = 2_000
    duplicate_groups = 150
    duplicate_entities = duplicate_groups * 2
    now = datetime.now(timezone.utc)
    rows = []
    for index in range(total_entities):
        entity_id = uuid.uuid4()
        if index < duplicate_entities:
            nct_id = f"NCT{(index // 2) + 1:08d}"
            mention_count = 3 if index % 2 == 0 else 1
        else:
            nct_id = f"NCT{duplicate_groups + index + 1:08d}"
            mention_count = 1
        rows.append(
            {
                "id": entity_id,
                "tenant_id": project.tenant_id,
                "created_at": now,
                "updated_at": now,
                "archived_at": None,
                "project_id": project.id,
                "entity_type": "clinical_trial",
                "canonical_name": f"Trial {index}",
                "aliases": [],
                "properties": {"nct_id": nct_id},
                "mention_count": mention_count,
                "source_documents": [],
                "context_summary": "",
                "projection_run_id": None,
                "source_asset_kind": "stress_fixture",
                "source_asset_id": None,
                "source_materialization_id": None,
                "source_locator": {"row": index},
                "output_locator": None,
                "projector_id": "scale_fixture",
                "write_scope": "scale_fixture",
                "confidence": 1.0,
                "review_status": "accepted",
            }
        )
    db_session.execute(Entity.__table__.insert(), rows)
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
    db_session.add(contract)
    db_session.commit()

    assert not hasattr(identity_resolution_runs, "_active_entities")

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    hard_summary = result.run.metadata_json["candidate_summary"]["hard_identifier"]
    assert hard_summary["source"] == "sql_grouped_claims"
    assert hard_summary["identifier_blocks"] == duplicate_groups
    assert hard_summary["duplicate_entities_loaded"] == duplicate_entities
    assert result.run.counts["entities_scanned"] == total_entities
    assert result.run.counts["identifier_claims_inserted"] == total_entities
    assert result.run.counts["candidate_pairs_considered"] == duplicate_groups
    assert result.run.counts["auto_merge"] == duplicate_groups
    assert result.run.counts["graph_changing_decisions"] == duplicate_groups
    assert result.graph_revision is not None

    membership_table_rows = db_session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id))).where(
            col(EntityGraphRevisionMembership.revision_id) == result.graph_revision.id
        )
    ).one()
    assert int(membership_table_rows or 0) == duplicate_groups
    assert result.graph_revision.metadata_json["membership_mode"] == "canonical_overrides"
    assert (
        result.graph_revision.metadata_json["membership_apply_strategy"]
        == "decision_disjoint_pairs"
    )
    assert result.graph_revision.metadata_json["membership_count"] == total_entities

    baseline_revision_id = project.active_entity_graph_revision_id
    assert baseline_revision_id is not None
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    archived_count = db_session.exec(
        select(func.count(col(Entity.id))).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).one()
    assert int(archived_count or 0) == duplicate_groups
    assert _active_count(db_session, project, "clinical_trial") == total_entities - duplicate_groups

    ir.activate_entity_graph_revision(
        db_session,
        revision_id=baseline_revision_id,
        tenant_id=project.tenant_id,
    )
    restored_archived_count = db_session.exec(
        select(func.count(col(Entity.id))).where(
            col(Entity.project_id) == project.id,
            col(Entity.archived_at).is_not(None),
        )
    ).one()
    assert int(restored_archived_count or 0) == 0
    assert _active_count(db_session, project, "clinical_trial") == total_entities


def _identifier_claims(
    session: Session,
    *,
    project: Project,
    namespace_name: str,
    entity_type_name: str,
    normalized_value: str,
    entities: list[Entity],
) -> None:
    namespace = {
        row.name: row for row in ir.seed_identity_namespaces(session, tenant_id=project.tenant_id)
    }[namespace_name]
    session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name=entity_type_name,
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=normalized_value,
                normalized_value=normalized_value,
                validation_status=IDENTIFIER_CLAIM_VALID,
                source_asset_kind="unit_test",
                source_locator={"entity": str(entity.id)},
            )
            for entity in entities
        ]
    )


def _active_count(session: Session, project: Project, entity_type: str) -> int:
    """What a person who may count the project's records is shown."""
    with acting_as(project.owner_id, project.tenant_id):
        return active_entity_counts_by_type(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )[entity_type]


def test_revision_activation_folds_member_identity_onto_canonical(
    db_session: Session,
    project: Project,
) -> None:
    """Revision-applied merges must not lose the member's identifying data.

    The operator merge path gap-fills keeper properties and unions aliases;
    the revision read model does the same fold at activation, so a merged
    entity carries every source system's identifiers on the live graph.
    """

    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="Summit Credit Union",
        aliases=["Summit CU"],
        properties={"group_id": "L-11111", "state": "WI"},
        mention_count=3,
    )
    member = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="SUMMIT CU",
        aliases=["SUMMIT C.U."],
        properties={"cu_ref": "CS222222", "state": "WISCONSIN"},
        mention_count=1,
    )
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
    db_session.add_all([keeper, member, contract])
    db_session.flush()
    _identifier_claims(
        db_session,
        project=project,
        namespace_name="nct_id",
        entity_type_name="clinical_trial",
        normalized_value="nct07654321",
        entities=[keeper, member],
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )
    assert result.graph_revision is not None
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=result.graph_revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.flush()
    db_session.refresh(keeper)
    db_session.refresh(member)

    assert member.archived_at is not None
    # Member fills the keeper's gaps; keeper wins on conflict.
    assert keeper.properties["cu_ref"] == "CS222222"
    assert keeper.properties["group_id"] == "L-11111"
    assert keeper.properties["state"] == "WI"
    # Member aliases and canonical name become keeper aliases.
    assert "SUMMIT CU" in keeper.aliases
    assert "SUMMIT C.U." in keeper.aliases
    assert "Summit CU" in keeper.aliases
    assert keeper.canonical_name not in keeper.aliases
