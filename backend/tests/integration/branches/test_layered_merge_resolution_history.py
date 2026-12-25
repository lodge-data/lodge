"""A branch's settled resolution history reaches Main with its chain.

The branch of ``test_layered_merge_graph_revisions`` resolves a duplicate pair
with a contract run. After the merge the run, its accepted decisions and their
candidate evidence are Main's (``merge_resolution_history``); a working copy's
id in a decision is re-pointed at its Main row with the pair key recomputed; a
branch decision replaces Main's open proposal for the same pair, while a later
Main decision beats an older branch one; and a run made under a contract
version the branch authored names Main's version after the merge.
"""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope, selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_admin import (
    carried_contract_values,
    supersede_contract,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    terminal_decision_pair_keys,
)
from backend.modules.ontology.identity_resolution.types_identifiers import pair_key
from backend.modules.project_branches import merge_layered
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.scripts.repairs import repair_merged_resolution_decisions as repair
from backend.tests.integration.branches.branch_merge_helpers import commit_everything, edit_main_entity
from backend.tests.integration.branches.test_layered_merge_graph_revisions import (
    World,
    _build_world,
    _merge,
    _person,
)

pytestmark = pytest.mark.integration


def _decision(
    project: Project,
    left: uuid.UUID,
    right: uuid.UUID,
    *,
    status: str,
    decided_at: datetime | None = None,
) -> EntityResolutionDecision:
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="gamma_person",
        pair_key=pair_key(left, right),
        source_entity_id=left,
        candidate_entity_id=right,
        source_kind="name_similarity",
        evidence_label="name",
        evidence_value="similar",
        status=status,
        protected=status == "rejected",
        decided_at=decided_at,
    )


def _carried(contract: EntityResolutionContract) -> dict:
    identity = {"tenant_id", "project_id", "entity_type_name"}
    return {k: v for k, v in carried_contract_values(contract).items() if k not in identity}


def _rows(session: Session, table: str, project: Project) -> list[dict]:
    return [
        dict(row._mapping)
        for row in session.execute(
            text(f"SELECT * FROM {table} WHERE project_id = :project ORDER BY id"),
            {"project": project.id},
        )
    ]


def test_run_decisions_and_candidates_become_mains(db_session: Session, project: Project) -> None:
    world = _build_world(db_session, project)
    branch_decisions = [
        row for row in _rows(db_session, "entity_resolution_decisions", project) if row["status"]
    ]
    assert branch_decisions and all(
        row["project_branch_id"] == world.branch.id for row in branch_decisions
    )
    runs = _rows(db_session, "entity_resolution_runs", project)
    assert runs and all(row["project_branch_id"] == world.branch.id for row in runs)

    report = _merge(db_session, world.branch)

    history = report["resolution_history"]
    assert history["decisions"] == len(branch_decisions), history
    for table in ("entity_resolution_decisions", "entity_resolution_runs"):
        assert {row["project_branch_id"] for row in _rows(db_session, table, project)} == {None}
    with project_branch_scope(None):
        settled = terminal_decision_pair_keys(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="gamma_person",
            contract_id=world.contract.id,
            run=None,
            pair_keys={row["pair_key"] for row in branch_decisions},
        )
    accepted = {row["pair_key"] for row in branch_decisions if row["status"] == "accepted"}
    assert accepted and accepted <= settled


@dataclass
class Review:
    world: World
    keeper: uuid.UUID
    rival: uuid.UUID
    employer: uuid.UUID
    candidate: uuid.UUID


def _world_with_review(db_session: Session, project: Project) -> Review:
    """The world, plus review of pairs naming an edited Main entity's working copy.

    Main holds an open proposal on (keeper, rival) and an accepted decision on
    (keeper, employer); the branch edits the keeper and rejects both pairs by
    the keeper's working copy, with candidate evidence under the branch's run
    for the first. (The branch's run already accepted (keeper, duplicate).) It
    also rejects a pair under an imported key that is not two entity ids.
    """

    world = _build_world(db_session, project)
    keeper, employer = world.keeper.id, world.relationship.to_entity_id
    rival = _person(project, "Gamma Rival", "0000-0002-1825-9999")
    db_session.add(rival)
    db_session.flush()
    run_id = db_session.execute(
        text("SELECT id FROM entity_resolution_runs WHERE project_branch_id = :branch"),
        {"branch": world.branch.id},
    ).scalar_one()
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db_session.add(_decision(project, keeper, rival.id, status="proposed"))
    db_session.add(
        _decision(
            project,
            keeper,
            employer,
            status="accepted",
            decided_at=base,
        )
    )
    db_session.commit()
    with selected_branch_scope(world.branch.id):
        keeper_copy = edit_main_entity(db_session, db_session.get(Entity, keeper), title="Prof").id
        db_session.flush()
        rejection = _decision(
            project, keeper_copy, rival.id, status="rejected", decided_at=base + timedelta(days=1)
        )
        db_session.add(rejection)
        db_session.add(
            _decision(
                project,
                keeper_copy,
                employer,
                status="rejected",
                decided_at=base + timedelta(days=1),
            )
        )
        imported = _decision(project, keeper_copy, rival.id, status="rejected", decided_at=base)
        imported.pair_key = "import:gamma-7"
        db_session.add(imported)
        db_session.flush()
        candidate = EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run_id,
            contract_id=world.contract.id,
            contract_version=world.contract.version,
            entity_type_name="gamma_person",
            pair_key=rejection.pair_key,
            source_entity_id=keeper_copy,
            candidate_entity_id=rival.id,
            source_kind="name_similarity",
            action="review",
            decision_id=rejection.id,
        )
        db_session.add(candidate)
        db_session.commit()
        candidate_id = candidate.id
    commit_everything(db_session, world.branch)
    return Review(world, keeper, rival.id, employer, candidate_id)


def test_review_on_a_working_copy_meets_mains_decisions(
    db_session: Session, project: Project
) -> None:
    review = _world_with_review(db_session, project)
    report = _merge(db_session, review.world.branch)

    by_pair: dict[str, list[dict]] = {}
    for row in _rows(db_session, "entity_resolution_decisions", project):
        if row["project_branch_id"] is None:
            by_pair.setdefault(row["pair_key"], []).append(row)
    over_rival = by_pair[pair_key(review.keeper, review.rival)]
    # The branch's rejection replaced Main's open proposal and names Main's row.
    assert [row["status"] for row in over_rival] == ["rejected"]
    assert over_rival[0]["source_entity_id"] == review.keeper
    # Main already settled (keeper, employer): its decision stands, the branch's
    # different outcome (found only once the copy is re-pointed) is reported.
    over_employer = by_pair[pair_key(review.keeper, review.employer)]
    assert [row["status"] for row in over_employer] == ["accepted"]
    assert report["resolution_history"]["conflicts"] == 1
    # A key of another shape is carried as it is.
    assert [row["status"] for row in by_pair["import:gamma-7"]] == ["rejected"]
    candidate = db_session.get(EntityResolutionCandidate, review.candidate)
    db_session.refresh(candidate)
    assert candidate.project_branch_id is None
    assert candidate.decision_id == over_rival[0]["id"]
    assert (candidate.source_entity_id, candidate.pair_key) == (
        review.keeper,
        over_rival[0]["pair_key"],
    )


def test_run_under_a_branch_contract_names_mains_version(
    db_session: Session, project: Project, admin_user: User
) -> None:
    world = _build_world(db_session, project)
    with selected_branch_scope(world.branch.id):
        branch_contract = supersede_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="gamma_person",
            current=db_session.get(EntityResolutionContract, world.contract.id),
            **{
                **_carried(world.contract),
                "qa_sample_size": (world.contract.qa_sample_size or 0) + 1,
            },
        )
        db_session.flush()
        branch_contract_id = branch_contract.id
        db_session.execute(
            text(
                "UPDATE entity_resolution_runs SET contract_id = :contract, "
                "contract_version = :version WHERE project_branch_id = :branch"
            ),
            {
                "contract": branch_contract.id,
                "version": branch_contract.version,
                "branch": world.branch.id,
            },
        )
        db_session.commit()

    # Promoting a contract edit takes the authority authoring one takes.
    run = enqueue_branch_run(
        db_session, branch=world.branch, action="merge", actor_id=admin_user.id
    )
    claimed = claim_branch_run(db_session, run_id=run.id)
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.expire_all()

    run = _rows(db_session, "entity_resolution_runs", project)[0]
    main_contract = db_session.execute(
        text(
            "SELECT id, version FROM entity_resolution_contracts WHERE project_id = :project "
            "AND project_branch_id IS NULL AND enabled ORDER BY version DESC LIMIT 1"
        ),
        {"project": project.id},
    ).one()
    assert run["project_branch_id"] is None
    assert (run["contract_id"], run["contract_version"]) == tuple(main_contract)
    assert main_contract.id != branch_contract_id


@pytest.mark.parametrize("batch_size", [1, 1000])
def test_repair_carries_the_history_of_a_branch_merged_before(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    batch_size: int,
) -> None:
    review = _world_with_review(db_session, project)
    branch_id = review.world.branch.id
    # A merge from before ``merge_resolution_history``: the chain reaches Main,
    # the decisions, runs and evidence stay with the branch.
    monkeypatch.setattr(merge_layered, "promote_resolution_history", lambda *_a, **_k: {})
    _merge(db_session, review.world.branch)
    labelled = _rows(db_session, "entity_resolution_decisions", project)
    left_behind = [row for row in labelled if row["project_branch_id"] == branch_id]
    assert len(left_behind) == 5

    out = io.StringIO()
    dry = repair.run_repair(db_session, branch_id, batch_size=batch_size, apply=False, out=out)
    assert dry["left_on_branch"] == dry["before"]
    log_path = tmp_path / "repair.jsonl"
    with log_path.open("w") as log:
        summary = repair.run_repair(
            db_session, branch_id, batch_size=batch_size, apply=True, log=log, out=out
        )

    # Only the decision Main had settled differently stays behind.
    assert summary["left_on_branch"]["decisions"] == {"rejected protected": 1}
    assert summary["totals"]["conflicts"] == 1
    assert summary["left_on_branch"]["entity_resolution_runs"] == 0
    main = {
        row["pair_key"]: row["status"]
        for row in _rows(db_session, "entity_resolution_decisions", project)
        if row["project_branch_id"] is None
    }
    assert main[pair_key(review.keeper, review.rival)] == "rejected"
    assert main[pair_key(review.keeper, review.employer)] == "accepted"
    deleted = [
        json.loads(line)
        for line in log_path.read_text().splitlines()
        if json.loads(line)["kind"] == "deleted_main_proposal"
    ]
    assert [row["row"]["status"] for row in deleted] == ["proposed"]
    # Re-running finds nothing left to carry.
    again = repair.run_repair(db_session, branch_id, batch_size=batch_size, apply=True, out=out)
    assert again["totals"].get("decisions", 0) == 0


def test_readiness_refuses_a_pair_main_settled_differently(
    db_session: Session, project: Project
) -> None:
    world = _build_world(db_session, project)
    rival = _person(project, "Gamma Rival", "0000-0002-1825-9998")
    db_session.add(rival)
    db_session.flush()
    db_session.add(_decision(project, world.keeper.id, rival.id, status="accepted"))
    db_session.commit()
    with selected_branch_scope(world.branch.id):
        db_session.add(_decision(project, world.keeper.id, rival.id, status="rejected"))
        db_session.commit()

    with pytest.raises(ValueError, match="branch checks failed"):
        _merge(db_session, world.branch)
    db_session.rollback()
    run = db_session.execute(
        text(
            "SELECT report FROM project_branch_merge_runs WHERE branch_id = :branch "
            "ORDER BY created_at DESC LIMIT 1"
        ),
        {"branch": world.branch.id},
    ).scalar_one()
    failed = [
        check["name"]
        for check in (run.get("checks") or {}).get("checks", [])
        if check["status"] == "failed"
    ]
    assert failed == ["resolution_decision_conflicts"], run
