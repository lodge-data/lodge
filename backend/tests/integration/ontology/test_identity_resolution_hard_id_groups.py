"""Multi-source identifier groups use bounded writes without weakening graph guards."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.hard_ids.candidate_spool import (
    hard_identifier_spool_fast_path_blocker,
    hard_identifier_spool_stats,
    mark_direct_relationship_collapses,
    populate_hard_identifier_spool,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)


def _group(session: Session, project: Project):
    namespace = next(
        row
        for row in ir.seed_identity_namespaces(session, tenant_id=project.tenant_id)
        if row.name == "doi"
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        activation_gate_config={"enabled": True},
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Source {index}",
            mention_count=4 - index,
            properties={f"source_{index}": "preserved"},
        )
        for index in range(4)
    ]
    session.add_all([contract, *entities])
    session.flush()
    claims = [
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="publication",
            namespace_id=namespace.id,
            namespace_name="doi",
            raw_value="10.7300/group",
            normalized_value="10.7300/group",
            validation_status="valid",
        )
        for entity in entities
    ]
    session.add_all(claims)
    session.flush()
    run = create_queued_resolution_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
        run_to_convergence=False,
    )
    return contract, entities, claims, run


def _prepare(session, contract, run):
    stats = populate_hard_identifier_spool(
        session,
        run=run,
        contract=contract,
        namespace="doi",
        pair_actions={},
    )
    blocker = hard_identifier_spool_fast_path_blocker(
        session,
        run=run,
        contract=contract,
        active_revision_id=None,
    )
    return stats, blocker


def test_worker_compiles_four_source_group_without_in_memory_candidates(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _contract, entities, _claims, run = _group(db_session, project)
    originals = {entity.id: dict(entity.properties) for entity in entities}
    db_session.commit()
    monkeypatch.setattr(
        resolution_runs,
        "backfill_identifier_claims_for_project",
        lambda *_args, **_kwargs: 0,
    )

    def reject_heap(*_args, **_kwargs):
        raise AssertionError("isolated hard-ID groups must use external candidate storage")

    monkeypatch.setattr(resolution_runs, "build_candidate_results", reject_heap)
    result = execute_queued_resolution_run(db_session, run_id=run.id)
    assert result is not None and result.run.status == "completed"
    assert result.run.counts["auto_merge"] == 3
    assert result.graph_revision is not None
    rows = db_session.execute(
        text("""
        SELECT member_entity_id, canonical_entity_id FROM entity_graph_revision_memberships
        WHERE revision_id = :revision_id
    """),
        {"revision_id": result.graph_revision.id},
    ).all()
    assert {(row.member_entity_id, row.canonical_entity_id) for row in rows} == {
        (entity.id, entities[0].id) for entity in entities[1:]
    }
    for entity in entities:
        db_session.refresh(entity)
        assert entity.properties == originals[entity.id]


def test_conflicting_identifier_groups_still_refuse_fast_path(
    db_session: Session,
    project: Project,
):
    contract, entities, claims, run = _group(db_session, project)
    for entity in entities[:2]:
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="publication",
                namespace_id=claims[0].namespace_id,
                namespace_name="doi",
                raw_value="10.7300/other",
                normalized_value="10.7300/other",
                validation_status="valid",
            )
        )
    # A third entity makes the second identifier produce a distinct pair;
    # duplicate pair keys alone do not express the conflicting component.
    claims[2].normalized_value = "10.7300/other"
    db_session.add(claims[2])
    db_session.flush()
    assert _prepare(db_session, contract, run)[1] == "candidate_endpoint_reused"


@pytest.mark.parametrize("reverse", [False, True])
def test_sibling_relationship_holds_entire_group(
    db_session: Session,
    project: Project,
    reverse: bool,
) -> None:
    contract, entities, _claims, run = _group(db_session, project)
    left, right = (entities[1], entities[2]) if not reverse else (entities[2], entities[1])
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=left.id,
            to_entity_id=right.id,
            relationship_type="cites",
            review_status="accepted",
        )
    )
    db_session.flush()
    stats, blocker = _prepare(db_session, contract, run)
    assert stats.candidate_pairs == 3 and blocker is None
    assert mark_direct_relationship_collapses(db_session, run=run) == 3
    assert hard_identifier_spool_stats(db_session).auto_merge == 0


@pytest.mark.parametrize("reverse", [False, True])
def test_protected_sibling_decision_blocks_group(
    db_session: Session,
    project: Project,
    reverse: bool,
) -> None:
    contract, entities, _claims, run = _group(db_session, project)
    left, right = (entities[1], entities[2]) if not reverse else (entities[2], entities[1])
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="publication",
            pair_key=str(uuid.uuid4()),
            source_kind="operator",
            evidence_label="review",
            evidence_value="different publications",
            status="rejected",
            protected=True,
            source_entity_id=left.id,
            candidate_entity_id=right.id,
            resolution_disposition="operator_decided",
        )
    )
    db_session.flush()
    assert _prepare(db_session, contract, run)[1] == "protected_cannot_link"


@pytest.mark.parametrize("decision_scope", ["main", "selected", "other"])
def test_sibling_decisions_follow_selected_branch_at_execution(
    db_session: Session, project: Project, decision_scope: str,
) -> None:
    branches = [ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name=f"branch-{i}",
        created_by=project.owner_id,
    ) for i in range(2)]
    db_session.add_all(branches)
    db_session.flush()
    with selected_branch_scope(branches[0].id):
        contract, entities, _claims, run = _group(db_session, project)
        decision_branch = {
            "main": None, "selected": branches[0].id, "other": branches[1].id,
        }[decision_scope]
        decision = EntityResolutionDecision(
            tenant_id=project.tenant_id, project_id=project.id,
            project_branch_id=decision_branch, entity_type_name="publication",
            pair_key=str(uuid.uuid4()), source_kind="operator", evidence_label="review",
            evidence_value="separate publications", status="rejected", protected=True,
            source_entity_id=entities[1].id, candidate_entity_id=entities[2].id,
            resolution_disposition="operator_decided",
        )
        with selected_branch_scope(decision_branch):
            db_session.add(decision)
            db_session.flush()
        assert _prepare(db_session, contract, run)[1] == (
            None if decision_scope == "other" else "protected_cannot_link"
        )
