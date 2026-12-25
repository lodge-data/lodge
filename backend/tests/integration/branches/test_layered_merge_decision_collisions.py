"""Two decisions of one branch that meet on one pair only after the re-point.

The branch edits Main's keeper, so it holds a working copy of it. It decided
(keeper, rival) by the keeper's logical id (``FIRST``), and again by the
working copy (``LAST``). The branch's unique index keeps the two apart; once
the copy is re-pointed they name one pair. Promotion used to keep whichever
decision it promoted first (in id order across batches) and report the other as
a conflict with "Main". The pair's winner (``merge_resolution_queue``): a
person's decision beats every other; an outcome beats ``superseded`` whatever
the times; among outcomes, or among superseded decisions, the last edit wins;
an agreeing protected decision keeps the winner protected. Main must hold that
winner after a merge and after the repair, whatever the batch size;
``correct_merged_decision_collisions`` fixes a member promoted before, and
leaves a decision Main held before the fork alone.
"""

from __future__ import annotations

import functools
import io
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import AUTO_APPLIED_DISPOSITION
from backend.models.knowledge.identity_resolution import EntityResolutionCandidate
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types_identifiers import pair_key
from backend.modules.project_branches import merge_layered
from backend.modules.project_branches.merge_resolution_history import (
    promote_resolution_history,
)
from backend.scripts.repairs import correct_merged_decision_collisions as correction
from backend.scripts.repairs import repair_merged_resolution_decisions as repair
from backend.tests.integration.branches.branch_merge_helpers import commit_everything, edit_main_entity
from backend.tests.integration.branches.test_layered_merge_graph_revisions import (
    World,
    _build_world,
    _merge,
    _person,
)
from backend.tests.integration.branches.test_layered_merge_resolution_history import _decision

pytestmark = pytest.mark.integration

#: Promotion walks the queue in id order: ``FIRST`` (the logical id's) comes first.
FIRST = uuid.UUID("00000000-0000-4000-8000-000000000001")
LAST = uuid.UUID("ffffffff-ffff-4fff-bfff-fffffffffff1")
AUTO = AUTO_APPLIED_DISPOSITION
T0 = datetime(2026, 9, 14, 1, 14, tzinfo=timezone.utc)
LATER = T0 + timedelta(hours=23, minutes=7)


@dataclass(frozen=True)
class Side:
    status: str
    protected: bool
    updated_at: datetime
    #: ``None`` with ``protected`` is a person's decision; ``auto_applied`` is not.
    disposition: str | None = None


ACCEPTED_EARLIER = Side("accepted", False, T0)
REJECTED_LATER = Side("rejected", True, LATER)


@dataclass
class Collision:
    world: World
    pair: str
    first: uuid.UUID
    last: uuid.UUID
    candidate: uuid.UUID


def _collision(
    db_session: Session,
    project: Project,
    first: Side = ACCEPTED_EARLIER,
    last: Side = REJECTED_LATER,
) -> Collision:
    world = _build_world(db_session, project)
    keeper = world.keeper.id
    rival = _person(project, "Gamma Rival", "0000-0002-1825-7777")
    db_session.add(rival)
    db_session.commit()
    run_id = db_session.execute(
        text("SELECT id FROM entity_resolution_runs WHERE project_branch_id = :branch"),
        {"branch": world.branch.id},
    ).scalar_one()
    with selected_branch_scope(world.branch.id):
        keeper_copy = edit_main_entity(db_session, db_session.get(Entity, keeper), title="Dr").id
        db_session.flush()
        decisions = []
        for decision_id, left, side in ((FIRST, keeper, first), (LAST, keeper_copy, last)):
            decision = _decision(project, left, rival.id, status=side.status)
            decision.id, decision.protected = decision_id, side.protected
            decision.updated_at = side.updated_at
            decision.resolution_disposition = side.disposition
            decisions.append(decision)
        db_session.add_all(decisions)
        rejection = decisions[1]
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
    return Collision(world, pair_key(keeper, rival.id), FIRST, LAST, candidate_id)


def _main_decisions(session: Session, project: Project, pair: str) -> list[dict]:
    return [
        dict(row._mapping)
        for row in session.execute(
            text(
                "SELECT * FROM entity_resolution_decisions WHERE project_id = :project "
                "AND project_branch_id IS NULL AND pair_key = :pair"
            ),
            {"project": project.id, "pair": pair},
        )
    ]


def _merge_in_batches(
    session: Session, monkeypatch: pytest.MonkeyPatch, collision: Collision, batch_size: int
) -> dict:
    monkeypatch.setattr(
        merge_layered,
        "promote_resolution_history",
        functools.partial(promote_resolution_history, batch_size=batch_size),
    )
    return _merge(session, collision.world.branch)


def _old_merge(session: Session, monkeypatch: pytest.MonkeyPatch, collision: Collision) -> None:
    """A merge from before ``merge_resolution_history``: decisions stay behind."""

    with monkeypatch.context() as old:
        old.setattr(merge_layered, "promote_resolution_history", lambda *_a, **_k: {})
        _merge(session, collision.world.branch)


@pytest.mark.parametrize("batch_size", [1, 5_000])
def test_the_merge_keeps_the_branchs_newest_decision(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, batch_size: int
) -> None:
    collision = _collision(db_session, project)
    report = _merge_in_batches(db_session, monkeypatch, collision, batch_size)

    main = _main_decisions(db_session, project, collision.pair)
    assert [(row["id"], row["status"], row["protected"]) for row in main] == [
        (collision.last, "rejected", True)
    ]
    assert report["resolution_history"]["conflicts"] == 0
    candidate = db_session.get(EntityResolutionCandidate, collision.candidate)
    assert candidate is not None and candidate.decision_id == collision.last


#: (first, last) -> the Main row after the merge: (which, status, protected).
RULES = {
    "an outcome promoted first beats a later superseded": (
        Side("rejected", True, T0),
        Side("superseded", False, LATER),
        (FIRST, "rejected", True),
    ),
    "an outcome promoted last beats a later superseded": (
        Side("superseded", False, LATER),
        Side("accepted", False, T0),
        (LAST, "accepted", False),
    ),
    "the later outcome wins": (
        Side("rejected", False, LATER),
        Side("accepted", True, T0, AUTO),
        (FIRST, "rejected", False),
    ),
    "a person's merge beats a later automated rejection": (
        Side("rejected", False, LATER),
        Side("accepted", True, T0),
        (LAST, "accepted", True),
    ),
    "an agreeing protected decision keeps the winner protected": (
        Side("rejected", True, T0, AUTO),
        Side("rejected", False, LATER),
        (LAST, "rejected", True),
    ),
    "a person's cannot-link beats a later automated rejection": (
        Side("rejected", True, T0),
        Side("rejected", False, LATER),
        (FIRST, "rejected", True),
    ),
    "the later of two superseded wins": (
        Side("superseded", False, LATER),
        Side("superseded", False, T0),
        (FIRST, "superseded", False),
    ),
}


@pytest.mark.parametrize("batch_size", [1, 5_000])
@pytest.mark.parametrize("rule", sorted(RULES))
def test_the_pairs_winner_reaches_main(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    rule: str,
    batch_size: int,
) -> None:
    first, last, (winner, status, protected) = RULES[rule]
    collision = _collision(db_session, project, first, last)
    report = _merge_in_batches(db_session, monkeypatch, collision, batch_size)

    main = _main_decisions(db_session, project, collision.pair)
    assert [(row["id"], row["status"], row["protected"]) for row in main] == [
        (winner, status, protected)
    ]
    assert report["resolution_history"]["conflicts"] == 0


def test_the_repair_keeps_the_branchs_newest_decision(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    collision = _collision(db_session, project)
    _old_merge(db_session, monkeypatch, collision)

    summary = repair.run_repair(
        db_session, collision.world.branch.id, batch_size=1, apply=True, out=io.StringIO()
    )

    assert summary["totals"]["conflicts"] == 0
    main = _main_decisions(db_session, project, collision.pair)
    assert [(row["id"], row["status"]) for row in main] == [(collision.last, "rejected")]


def _promote_as_the_bug_did(session: Session, collision: Collision) -> None:
    """``FIRST`` promoted first; ``LAST`` left behind, its references
    re-pointed at ``FIRST``."""

    session.execute(
        text("UPDATE entity_resolution_decisions SET project_branch_id = NULL WHERE id = :id"),
        {"id": collision.first},
    )
    session.execute(
        text(
            "UPDATE entity_resolution_candidates SET decision_id = :winner "
            "WHERE decision_id = :loser"
        ),
        {"winner": collision.first, "loser": collision.last},
    )
    session.commit()


def _main_before_fork(session: Session, project: Project, collision: Collision) -> str:
    """A pair Main accepted before the branch forked; the branch rejected it later."""

    world = collision.world
    rival = _person(project, "Gamma Rival Two", "0000-0002-1825-7778")
    session.add(rival)
    session.flush()
    held = _decision(project, world.keeper.id, rival.id, status="accepted")
    held.updated_at = T0
    session.add(held)
    session.flush()
    session.execute(
        text("UPDATE entity_resolution_decisions SET created_at = :at WHERE id = :id"),
        {"at": world.branch.created_at - timedelta(days=1), "id": held.id},
    )
    session.commit()
    with selected_branch_scope(world.branch.id):
        copy = session.execute(
            text("SELECT source_entity_id FROM entity_resolution_decisions WHERE id = :id"),
            {"id": collision.last},
        ).scalar_one()
        later = _decision(project, copy, rival.id, status="rejected")
        later.updated_at = T0 + timedelta(days=2)
        session.add(later)
        session.commit()
    return pair_key(world.keeper.id, rival.id)


def test_correction_gives_main_the_newer_decision_of_the_same_branch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    collision = _collision(db_session, project)
    held_pair = _main_before_fork(db_session, project, collision)
    _old_merge(db_session, monkeypatch, collision)
    _promote_as_the_bug_did(db_session, collision)
    branch_id = collision.world.branch.id
    before = _main_decisions(db_session, project, collision.pair)
    assert [(row["id"], row["status"]) for row in before] == [(collision.first, "accepted")]

    dry = correction.run_correction(db_session, branch_id, apply=False, out=io.StringIO())
    assert dry["corrected"] == 1 and dry["main_kept"] == {"main_before_fork": 1}, dry
    assert dry["transitions"] == {"accepted -> rejected protected": 1}
    assert _main_decisions(db_session, project, collision.pair) == before, "a dry run wrote"

    # A promotion log that does not name the Main row as a winner keeps it.
    log = tmp_path / "promotion.jsonl"
    log.write_text(
        json.dumps({"kind": "decision", "id": str(uuid.uuid4()), "winner_id": None}) + "\n"
    )
    unproven = correction.run_correction(
        db_session,
        branch_id,
        apply=False,
        promoted=correction.promoted_winners(log),
        out=io.StringIO(),
    )
    assert unproven["corrected"] == 0
    assert unproven["main_kept"] == {"main_before_fork": 1, "not_promoted_per_log": 1}

    record = tmp_path / "correct.jsonl"
    with record.open("w") as out_log:
        applied = correction.run_correction(
            db_session, branch_id, apply=True, log=out_log, out=io.StringIO()
        )
    assert applied["corrected"] == 1
    after = _main_decisions(db_session, project, collision.pair)
    assert [(row["id"], row["status"], row["protected"]) for row in after] == [
        (collision.first, "rejected", True)
    ]
    assert after[0]["source_entity_id"] == collision.world.keeper.id
    assert after[0]["updated_at"] == LATER.replace(tzinfo=None)
    held = _main_decisions(db_session, project, held_pair)
    assert [row["status"] for row in held] == ["accepted"]
    # The rejection's evidence (still the branch's) names the Main row.
    assert (
        db_session.execute(
            text("SELECT decision_id FROM entity_resolution_candidates WHERE id = :id"),
            {"id": collision.candidate},
        ).scalar_one()
        == collision.first
    )
    lines = [json.loads(line) for line in record.read_text().splitlines()]
    corrected = [line for line in lines if line["kind"] == "correction"]
    assert [
        (line["main_before"]["status"], line["main_after"]["status"], line["branch_row"]["id"])
        for line in corrected
    ] == [("accepted", "rejected", str(collision.last))]
    assert [line["reason"] for line in lines if line["kind"] == "main_kept"] == ["main_before_fork"]

    again = correction.run_correction(db_session, branch_id, apply=True, out=io.StringIO())
    assert again["corrected"] == again["protected"] == 0
    assert again["main_kept"]["agrees"] == 1, again


#: (Main row the bug promoted, the branch decision left behind) -> verdict, transition.
CORRECTIONS = {
    "an outcome replaces a later superseded": (
        Side("superseded", False, LATER),
        Side("accepted", False, T0),
        "correct",
        "superseded -> accepted",
    ),
    "a later superseded never replaces an outcome": (
        Side("rejected", True, T0),
        Side("superseded", False, LATER),
        "main_wins",
        None,
    ),
    "an agreeing later decision never unprotects": (
        Side("rejected", True, T0),
        Side("rejected", False, LATER),
        "agrees",
        None,
    ),
    "an agreeing protected decision protects Main's": (
        Side("rejected", False, LATER),
        Side("rejected", True, T0),
        "protect",
        "rejected -> rejected protected",
    ),
    "a later outcome keeps protection from its agreeing twins only": (
        Side("accepted", True, T0, AUTO),
        Side("rejected", False, LATER),
        "correct",
        "accepted protected -> rejected",
    ),
    "a person's merge on Main is never corrected away": (
        Side("accepted", True, T0),
        Side("rejected", False, LATER),
        "main_wins",
        None,
    ),
    "two superseded agree": (
        Side("superseded", False, T0),
        Side("superseded", False, LATER),
        "agrees",
        None,
    ),
}


@pytest.mark.parametrize("case", sorted(CORRECTIONS))
def test_correction_applies_the_rule(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    main_side, branch_side, verdict, transition = CORRECTIONS[case]
    collision = _collision(db_session, project, main_side, branch_side)
    _old_merge(db_session, monkeypatch, collision)
    _promote_as_the_bug_did(db_session, collision)

    applied = correction.run_correction(
        db_session, collision.world.branch.id, apply=True, out=io.StringIO()
    )

    assert applied["transitions"] == ({transition: 1} if transition else {}), applied
    if verdict in ("correct", "protect"):
        assert applied["corrected" if verdict == "correct" else "protected"] == 1
    else:
        assert applied["main_kept"] == {verdict: 1}, applied
    main = _main_decisions(db_session, project, collision.pair)
    expected = main_side
    if verdict == "correct":
        expected = branch_side
    elif verdict == "protect":
        expected = Side(main_side.status, True, main_side.updated_at)
    assert [(r["id"], r["status"], r["protected"], r["updated_at"]) for r in main] == [
        (
            collision.first,
            expected.status,
            expected.protected,
            expected.updated_at.replace(tzinfo=None),
        )
    ]
