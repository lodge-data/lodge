"""Branch write cases for entity resolution contracts, runs, and decisions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.tests.support.branch_main_writes import BranchWriteCase, main_row

_TYPE = "publication"


def _skip_worker_enqueue(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.api.admin_entity import resolution_run_resume, resolution_runs

    monkeypatch.setattr(resolution_runs, "enqueue_entity_resolution_run", lambda **_: None)
    monkeypatch.setattr(resolution_run_resume, "enqueue_entity_resolution_run", lambda **_: None)


def _contract(session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=_TYPE,
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        weak_identifier_namespaces=[],
        qa_sample_size=25,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    session.add(contract)
    session.flush()
    return contract


def _publications(session: Session, project: Project) -> list[Entity]:
    rows = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=_TYPE,
            canonical_name=f"Publication {index}",
            aliases=[],
            properties={"doi": "10.1000/branch"},
            mention_count=1,
        )
        for index in range(2)
    ]
    session.add_all(rows)
    session.flush()
    return rows


def _seed_with_run(status: str | None) -> Callable[[Session, Project, User], dict[str, Any]]:
    def seed(session: Session, project: Project, _user: User) -> dict[str, Any]:
        contract = _contract(session, project)
        source, candidate = _publications(session, project)
        first, second = sorted([str(source.id), str(candidate.id)])
        decision = EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=_TYPE,
            pair_key=f"{first}:{second}",
            source_entity_id=source.id,
            candidate_entity_id=candidate.id,
            status=RESOLUTION_DECISION_PROPOSED,
            source_kind="test",
            evidence_label="doi",
            evidence_value="10.1000/branch",
            source_entity_snapshot={},
            candidate_entity_snapshot={},
        )
        session.add(decision)
        run = None
        if status is not None:
            run = EntityResolutionRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                contract_id=contract.id,
                contract_version=1,
                entity_type_name=_TYPE,
                status=status,
                engine="sql_deterministic",
            )
            session.add(run)
        session.commit()
        return {
            "project": project,
            "contract": contract,
            "source": source,
            "candidate": candidate,
            "decision": decision,
            "run": run,
            "run_status": status,
        }

    return seed


def _contract_patch(body: dict[str, Any]):
    def request(context: dict[str, Any], _attempt: int):
        return (
            "PATCH",
            f"/api/admin/entity-resolution-contracts/{context['contract'].id}",
            body,
        )

    return request


def _contract_unchanged(session: Session, context: dict[str, Any]) -> None:
    contract = main_row(session, EntityResolutionContract, context["contract"].id)
    assert contract.enabled is True
    assert contract.qa_sample_size == 25
    _graph_unchanged(session, context)


def _graph_unchanged(session: Session, context: dict[str, Any]) -> None:
    for key in ("source", "candidate"):
        entity = main_row(session, Entity, context[key].id)
        assert entity.archived_at is None
    decision = main_row(session, EntityResolutionDecision, context["decision"].id)
    assert decision.status == RESOLUTION_DECISION_PROPOSED
    if context["run"] is not None:
        run = main_row(session, EntityResolutionRun, context["run"].id)
        assert run.status == context["run_status"]


def _run_create_request(context: dict[str, Any], _attempt: int):
    return (
        "POST",
        "/api/admin/entity-resolution-runs",
        {"project_id": str(context["project"].id), "contract_id": str(context["contract"].id)},
    )


def _runs_only_on_branch(session: Session, context: dict[str, Any]) -> None:
    _contract_unchanged(session, context)
    runs = session.exec(
        select(EntityResolutionRun)
        .where(EntityResolutionRun.project_id == context["project"].id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [run.project_branch_id for run in runs] == [context["branch_id"]]


def _run_action(action: str, body: dict[str, Any] | None = None):
    def request(context: dict[str, Any], _attempt: int):
        return ("POST", f"/api/admin/entity-resolution-runs/{context['run'].id}/{action}", body)

    return request


def _decision_action(action: str, body: dict[str, Any] | Callable[[dict[str, Any]], Any]):
    def request(context: dict[str, Any], _attempt: int):
        payload = body(context) if callable(body) else body
        return (
            "POST",
            f"/api/admin/entity-resolution-decisions/{context['decision'].id}/{action}",
            payload,
        )

    return request


RESOLUTION_CASES: list[BranchWriteCase] = [
    BranchWriteCase(
        route="PATCH /api/admin/entity-resolution-contracts/{contract_id}",
        seed=_seed_with_run(None),
        request=_contract_patch({"qa_sample_size": 10}),
        verify_main=_contract_unchanged,
    ),
    BranchWriteCase(
        route="PATCH /api/admin/entity-resolution-contracts/{contract_id} (enabled=false)",
        seed=_seed_with_run(None),
        request=_contract_patch({"enabled": False}),
        verify_main=_contract_unchanged,
        main_only_status=409,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-runs",
        seed=_seed_with_run(None),
        request=_run_create_request,
        verify_main=_runs_only_on_branch,
        # The second request finds the first run still queued for the contract.
        ok_statuses=(201, 409),
        prepare=_skip_worker_enqueue,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-runs/{run_id}/cancel",
        seed=_seed_with_run("queued"),
        request=_run_action("cancel"),
        verify_main=_graph_unchanged,
        main_only_status=409,
        prepare=_skip_worker_enqueue,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-runs/{run_id}/retry",
        seed=_seed_with_run("failed"),
        request=_run_action("retry"),
        verify_main=_graph_unchanged,
        main_only_status=409,
        prepare=_skip_worker_enqueue,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-runs/{run_id}/resume",
        seed=_seed_with_run("running"),
        request=_run_action("resume", {"embedding_reservoir_ceiling": 100}),
        verify_main=_graph_unchanged,
        main_only_status=409,
        prepare=_skip_worker_enqueue,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-decisions/{decision_id}/accept",
        seed=_seed_with_run(None),
        request=_decision_action(
            "accept", lambda context: {"keeper_entity_id": str(context["source"].id)}
        ),
        verify_main=_graph_unchanged,
        main_only_status=409,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-decisions/{decision_id}/reject",
        seed=_seed_with_run(None),
        request=_decision_action("reject", {"note": None, "protected": True}),
        verify_main=_graph_unchanged,
        main_only_status=409,
    ),
]
