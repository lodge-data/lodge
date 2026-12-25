"""Queue-count stats for resolution decisions."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution import decision_stats
from backend.modules.ontology.resolution.decision_queries import active_run_status_by_type


def _entity(db_session: Session, project: Project, name: str, *, archived: bool = False) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="sports_team",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        archived_at=utcnow() if archived else None,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _decision(
    db_session: Session,
    project: Project,
    source: Entity,
    candidate: Entity,
    status: str,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="sports_team",
        pair_key=":".join(sorted([str(source.id), str(candidate.id)])),
        source_entity_id=source.id,
        candidate_entity_id=candidate.id,
        status=status,
        source_kind="probabilistic",
        evidence_label="name_similarity",
        evidence_value="0.90",
        evidence={},
    )
    db_session.add(decision)
    db_session.flush()
    return decision


def test_decision_stats_counts_by_status_and_open_pairs_by_type(
    db_session: Session, project: Project
) -> None:
    open_source = _entity(db_session, project, "Boston College")
    open_candidate = _entity(db_session, project, "BC Eagles")
    rejected_source = _entity(db_session, project, "Clandon")
    rejected_candidate = _entity(db_session, project, "Clarrow")
    _decision(db_session, project, open_source, open_candidate, RESOLUTION_DECISION_PROPOSED)
    _decision(
        db_session, project, rejected_source, rejected_candidate, RESOLUTION_DECISION_REJECTED
    )

    stats = decision_stats(db_session, tenant_id=project.tenant_id, project_id=project.id)

    assert stats["by_status"] == {
        RESOLUTION_DECISION_PROPOSED: 1,
        RESOLUTION_DECISION_REJECTED: 1,
    }
    assert stats["proposed_by_type"] == {"sports_team": 1}


def test_decision_stats_excludes_archived_pairs_from_proposed(
    db_session: Session, project: Project
) -> None:
    live_source = _entity(db_session, project, "T. Quarrow")
    archived_candidate = _entity(db_session, project, "Quarrow", archived=True)
    _decision(db_session, project, live_source, archived_candidate, RESOLUTION_DECISION_PROPOSED)

    stats = decision_stats(db_session, tenant_id=project.tenant_id, project_id=project.id)

    # An archived side hides the pair from the review queue, so it must not
    # inflate the proposed count the reviewer sees.
    assert stats["by_status"][RESOLUTION_DECISION_PROPOSED] == 0
    assert stats["proposed_by_type"] == {}


def test_decision_stats_scopes_to_project(db_session: Session, project: Project) -> None:
    source = _entity(db_session, project, "FSU")
    candidate = _entity(db_session, project, "LSU")
    decision = _decision(db_session, project, source, candidate, RESOLUTION_DECISION_PROPOSED)

    stats = decision_stats(db_session, tenant_id=decision.tenant_id, project_id=uuid.uuid4())

    assert stats["by_status"][RESOLUTION_DECISION_PROPOSED] == 0
    assert stats["proposed_by_type"] == {}


def test_decision_list_pages_and_filters_at_api_boundary(admin_client, db_session, project):
    source = _entity(db_session, project, "Source")
    decisions = [
        _decision(
            db_session,
            project,
            source,
            _entity(db_session, project, f"Candidate {i}"),
            RESOLUTION_DECISION_REJECTED,
        )
        for i in range(3)
    ]
    decisions[-1].entity_type_name = "person"
    db_session.add(decisions[-1])
    db_session.commit()
    params = {
        "project_id": str(project.id),
        "entity_type": "sports_team",
        "status": "rejected",
        "limit": 1,
    }
    first = admin_client.get("/api/admin/entity-resolution-decisions", params=params)
    second = admin_client.get(
        "/api/admin/entity-resolution-decisions", params={**params, "offset": 1}
    )
    exhausted = admin_client.get(
        "/api/admin/entity-resolution-decisions", params={**params, "offset": 2}
    )
    assert first.status_code == second.status_code == exhausted.status_code == 200
    assert {first.json()[0]["id"], second.json()[0]["id"]} == {str(d.id) for d in decisions[:2]}
    assert exhausted.json() == []
    invalid = admin_client.get(
        "/api/admin/entity-resolution-decisions", params={**params, "offset": -1}
    )
    assert invalid.status_code == 422


def _contract(
    db_session: Session, project: Project, entity_type_name: str
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
    )
    db_session.add(contract)
    db_session.flush()
    return contract


def _run(
    db_session: Session,
    project: Project,
    contract: EntityResolutionContract,
    status: str,
) -> EntityResolutionRun:
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=status,
        # graph_repair runs sit outside the one-active-root-run unique index,
        # so a type can hold several unfinished runs in one test.
        engine="graph_repair",
    )
    db_session.add(run)
    db_session.flush()
    return run


def test_active_run_status_reports_the_most_advanced_unfinished_run_per_type(
    db_session: Session, project: Project
) -> None:
    person = _contract(db_session, project, "person")
    team = _contract(db_session, project, "sports_team")
    agreement = _contract(db_session, project, "agreement")
    _run(db_session, project, person, RESOLUTION_RUN_QUEUED)
    _run(db_session, project, person, RESOLUTION_RUN_RUNNING)
    _run(db_session, project, team, RESOLUTION_RUN_PENDING)
    _run(db_session, project, team, RESOLUTION_RUN_QUEUED)
    _run(db_session, project, agreement, RESOLUTION_RUN_COMPLETED)

    by_type = active_run_status_by_type(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )

    # A finished run is not work in progress, so the agreement type is absent.
    assert by_type == {"person": RESOLUTION_RUN_RUNNING, "sports_team": RESOLUTION_RUN_QUEUED}


def test_active_run_status_scopes_to_project_and_tenant(
    db_session: Session, project: Project
) -> None:
    _run(db_session, project, _contract(db_session, project, "person"), RESOLUTION_RUN_RUNNING)

    assert (
        active_run_status_by_type(db_session, tenant_id=project.tenant_id, project_id=uuid.uuid4())
        == {}
    )
    assert (
        active_run_status_by_type(db_session, tenant_id=uuid.uuid4(), project_id=project.id) == {}
    )


def test_active_run_status_respects_the_ambient_branch_scope(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project, "person")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
    )
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        _run(db_session, project, contract, RESOLUTION_RUN_RUNNING)

    on_main = active_run_status_by_type(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    with project_branch_scope(branch.id):
        on_branch = active_run_status_by_type(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )

    # A run started on a branch is that branch's work, not Main's.
    assert on_main == {}
    assert on_branch == {"person": RESOLUTION_RUN_RUNNING}


def test_decision_stats_api_reports_active_runs_by_type(admin_client, db_session, project):
    _run(db_session, project, _contract(db_session, project, "person"), RESOLUTION_RUN_QUEUED)
    db_session.commit()

    response = admin_client.get(
        "/api/admin/entity-resolution-decisions/stats", params={"project_id": str(project.id)}
    )

    assert response.status_code == 200, response.text
    assert response.json()["active_runs_by_type"] == {"person": RESOLUTION_RUN_QUEUED}
