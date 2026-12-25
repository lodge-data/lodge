from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.candidate_compaction import (
    dedupe_review_candidate_rows,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import make_contract, make_run


def test_one_row_survives_per_repeatedly_proposed_pair(
    db_session: Session,
    project: Project,
) -> None:
    """Every pass re-proposes an unresolved pair; only the newest row is kept.

    One row per run, not many within a run -- uq_entity_resolution_candidates_
    run_pair_source already prevents the latter. The backlog is built by
    successive runs, which is exactly what 397 runs did on that archive.
    """

    contract = make_contract(db_session, project, entity_type_name="organization")
    runs = [_run(db_session, project, contract) for _ in range(5)]
    a, b = _pair(db_session, project)
    other_a, other_b = _pair(db_session, project)

    for run in runs:
        _candidate(db_session, project, run, a, b, RESOLUTION_CANDIDATE_REVIEW)
    _candidate(db_session, project, runs[0], other_a, other_b, RESOLUTION_CANDIDATE_REVIEW)
    db_session.commit()
    run = runs[-1]

    result = dedupe_review_candidate_rows(db_session, run=run)
    db_session.commit()

    assert result["deduped_count"] == 4
    survivors = db_session.exec(
        select(EntityResolutionCandidate).where(EntityResolutionCandidate.project_id == project.id)
    ).all()
    assert len(survivors) == 2
    assert sorted(c.pair_key for c in survivors) == sorted(
        [_pair_key(a, b), _pair_key(other_a, other_b)]
    )


def test_the_newest_row_is_the_one_kept(
    db_session: Session,
    project: Project,
) -> None:
    """The newest row carries the most recent scoring evidence."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    older = _run(db_session, project, contract)
    newer = _run(db_session, project, contract)
    a, b = _pair(db_session, project)
    _candidate(db_session, project, older, a, b, RESOLUTION_CANDIDATE_REVIEW, score=0.11)
    _candidate(db_session, project, newer, a, b, RESOLUTION_CANDIDATE_REVIEW, score=0.99)
    db_session.commit()
    run = newer

    dedupe_review_candidate_rows(db_session, run=run)
    db_session.commit()

    survivor = db_session.exec(select(EntityResolutionCandidate)).one()
    assert survivor.score == 0.99


def test_non_review_actions_are_untouched(
    db_session: Session,
    project: Project,
) -> None:
    """Compaction owns terminal candidates; this only collapses queue backlog."""

    contract = make_contract(db_session, project, entity_type_name="organization")
    runs = [_run(db_session, project, contract) for _ in range(3)]
    a, b = _pair(db_session, project)
    for r in runs:
        _candidate(db_session, project, r, a, b, RESOLUTION_CANDIDATE_AUTO_MERGE)
    db_session.commit()
    run = runs[-1]

    result = dedupe_review_candidate_rows(db_session, run=run)
    db_session.commit()
    assert result["deduped_count"] == 0
    assert len(db_session.exec(select(EntityResolutionCandidate)).all()) == 3


def _run(db_session: Session, project: Project, contract):
    run = make_run(db_session, project, contract)
    run.entity_type_name = "organization"
    db_session.add(run)
    db_session.flush()
    return run


def _pair(db_session: Session, project: Project) -> tuple[Entity, Entity]:
    made = []
    for _ in range(2):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Org {uuid.uuid4()}",
        )
        db_session.add(entity)
        made.append(entity)
    db_session.flush()
    return made[0], made[1]


def _pair_key(a: Entity, b: Entity) -> str:
    return ":".join(sorted([str(a.id), str(b.id)]))


def _candidate(db_session, project, run, a, b, action, score: float = 0.5) -> None:
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=run.contract_id,
            contract_version=run.contract_version,
            entity_type_name="organization",
            pair_key=_pair_key(a, b),
            source_entity_id=a.id,
            candidate_entity_id=b.id,
            source_kind="test",
            score=score,
            action=action,
        )
    )
    db_session.flush()
