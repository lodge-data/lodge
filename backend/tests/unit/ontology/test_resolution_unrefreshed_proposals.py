"""Retiring review proposals a newer completed run did not refresh.

The cut is ``updated_at < run.started_at``: the decision upsert rewrites every
proposal a run re-proposes. Only open, unprotected proposals of the run's type,
project, branch and tenant close, and they close as superseded, never rejected,
so no pair becomes terminal.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.unrefreshed_proposals import (
    cycle_covered_every_candidate,
    preview_unrefreshed_proposals,
    supersede_after_converged_cycle,
    supersede_unrefreshed_proposals,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import make_contract, make_run

pytestmark = pytest.mark.unit


def _decision(
    session: Session,
    project: Project,
    *,
    entity_type_name: str = "person",
    status: str = "proposed",
    protected: bool = False,
    age: timedelta,
) -> EntityResolutionDecision:
    left, right = sorted((uuid.uuid4(), uuid.uuid4()), key=str)
    stamp = utcnow() - age
    row = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        pair_key=f"{left}:{right}",
        source_kind="binary_fs_sample",
        evidence_label="insufficient_context",
        evidence_value="undecided",
        status=status,
        protected=protected,
        source_entity_snapshot={"canonical_name": "Milo Carver"},
        candidate_entity_snapshot={"canonical_name": "Dorian Rutland"},
        created_at=stamp,
        updated_at=stamp,
    )
    session.add(row)
    session.flush()
    return row


def _completed_run(session: Session, project: Project, *, started_ago: timedelta):
    run = make_run(session, project, make_contract(session, project, entity_type_name="person"))
    run.started_at = utcnow() - started_ago
    session.add(run)
    session.flush()
    return run


def test_only_stale_open_unprotected_proposals_of_the_type_close(
    db_session: Session, project: Project
) -> None:
    run = _completed_run(db_session, project, started_ago=timedelta(hours=1))
    stale = _decision(db_session, project, age=timedelta(hours=3))
    fresh = _decision(db_session, project, age=timedelta(minutes=5))
    protected = _decision(db_session, project, age=timedelta(hours=3), protected=True)
    other_type = _decision(
        db_session, project, age=timedelta(hours=3), entity_type_name="organization"
    )
    rejected = _decision(db_session, project, age=timedelta(hours=3), status="rejected")

    preview = preview_unrefreshed_proposals(db_session, run=run)
    assert preview.count == 1
    assert [row.id for row in preview.sample] == [stale.id]

    assert supersede_unrefreshed_proposals(db_session, run=run, actor_id=None) == 1
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, stale.id).status == "superseded"
    assert db_session.get(EntityResolutionDecision, fresh.id).status == "proposed"
    assert db_session.get(EntityResolutionDecision, protected.id).status == "proposed"
    assert db_session.get(EntityResolutionDecision, other_type.id).status == "proposed"
    assert db_session.get(EntityResolutionDecision, rejected.id).status == "rejected"


def test_a_preview_changes_nothing(db_session: Session, project: Project) -> None:
    run = _completed_run(db_session, project, started_ago=timedelta(hours=1))
    stale = _decision(db_session, project, age=timedelta(hours=3))

    assert preview_unrefreshed_proposals(db_session, run=run).count == 1
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, stale.id).status == "proposed"


@pytest.mark.parametrize("problem", ["running", "pass", "truncated", "never_started"])
def test_refuses_a_run_that_cannot_vouch_for_the_queue(
    db_session: Session, project: Project, problem: str
) -> None:
    run = _completed_run(db_session, project, started_ago=timedelta(hours=1))
    if problem == "running":
        run.status = "running"
    elif problem == "pass":
        run.metadata_json = {"resolution_cycle": {"cycle_run_id": str(uuid.uuid4())}}
    elif problem == "truncated":
        run.metadata_json = {"resolution_cycle": {"passes": [{"candidate_pairs_truncated": True}]}}
    else:
        run.started_at = None
    _decision(db_session, project, age=timedelta(hours=3))

    with pytest.raises(InvalidResolutionDecisionError):
        preview_unrefreshed_proposals(db_session, run=run)
    with pytest.raises(InvalidResolutionDecisionError):
        supersede_unrefreshed_proposals(db_session, run=run, actor_id=None)


_FULL_PASS = {"blind_entities": 0, "saturated_entities": 0, "candidate_pairs_truncated": False}


@pytest.mark.parametrize(
    ("passes", "covered"),
    [
        ([_FULL_PASS], True),
        ([], False),
        ([{**_FULL_PASS, "candidate_pairs_truncated": True}, _FULL_PASS], False),
        ([{**_FULL_PASS, "sql_blocking_truncated": True}], False),
        ([{**_FULL_PASS, "activation_gate_blocked": True}], False),
        ([_FULL_PASS, {**_FULL_PASS, "blind_entities": 3}], False),
        ([_FULL_PASS, {**_FULL_PASS, "saturated_entities": 1}], False),
    ],
)
def test_coverage_requires_every_pass_to_see_its_whole_frontier(
    passes: list[dict], covered: bool
) -> None:
    assert cycle_covered_every_candidate(passes) is covered


def test_a_converged_fully_covered_cycle_retires_what_it_did_not_refresh(
    db_session: Session, project: Project
) -> None:
    root = _completed_run(db_session, project, started_ago=timedelta(hours=1))
    root.status = "running"
    stale = _decision(db_session, project, age=timedelta(hours=3))
    fresh = _decision(db_session, project, age=timedelta(minutes=5))

    retired = supersede_after_converged_cycle(
        db_session, root=root, converged=True, passes=[_FULL_PASS]
    )

    assert retired == 1
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, stale.id).status == "superseded"
    assert db_session.get(EntityResolutionDecision, fresh.id).status == "proposed"


@pytest.mark.parametrize(
    ("converged", "passes"),
    [(False, [_FULL_PASS]), (True, [{**_FULL_PASS, "blind_entities": 2}])],
)
def test_an_unconverged_or_partial_cycle_retires_nothing(
    db_session: Session, project: Project, converged: bool, passes: list[dict]
) -> None:
    root = _completed_run(db_session, project, started_ago=timedelta(hours=1))
    stale = _decision(db_session, project, age=timedelta(hours=3))

    assert (
        supersede_after_converged_cycle(db_session, root=root, converged=converged, passes=passes)
        == 0
    )
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, stale.id).status == "proposed"
