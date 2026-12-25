from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import judge_backlog
from backend.modules.ontology.identity_resolution.judge_backlog import (
    drain_review_backlog_with_judge,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    PairResolution,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import make_contract, make_run

pytestmark = pytest.mark.usefixtures("acting_admin")


def _judge(monkeypatch, verdicts: dict[str, PairResolution]) -> list[set[str]]:
    """Stub the judge and record which pair keys it was asked about."""

    asked: list[set[str]] = []

    def fake(session, *, entities, pair_keys, **kw):
        asked.append(set(pair_keys))
        return SimpleNamespace(
            outcomes={k: v for k, v in verdicts.items() if k in pair_keys},
            scoring_backend="llm_judge",
        )

    monkeypatch.setattr(judge_backlog, "run_llm_judge_pair_scores", fake)
    return asked


def test_judge_verdicts_settle_queued_pairs(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """A merge verdict accepts, a distinct verdict rejects, unsure stays queued."""

    run = _run_for(db_session, project)
    merge_pair = _queued_pair(db_session, project, run)
    distinct_pair = _queued_pair(db_session, project, run)
    unsure_pair = _queued_pair(db_session, project, run)
    db_session.commit()

    _judge(
        monkeypatch,
        {
            merge_pair.pair_key: PairResolution(SAME_ENTITY, 0.99),
            distinct_pair.pair_key: PairResolution(DISTINCT, 0.97),
            unsure_pair.pair_key: PairResolution(INSUFFICIENT_CONTEXT, 0.0),
        },
    )

    result = drain_review_backlog_with_judge(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        max_pairs=10,
    )

    assert result.considered == 3
    assert result.judged == 3
    assert result.accepted == 1
    assert result.rejected == 1

    statuses = {
        d.pair_key: d.status for d in db_session.exec(select(EntityResolutionDecision)).all()
    }
    assert statuses[merge_pair.pair_key] == RESOLUTION_DECISION_ACCEPTED
    assert statuses[distinct_pair.pair_key] == RESOLUTION_DECISION_REJECTED
    # The unsure one is exactly what a human still has to look at.
    assert statuses[unsure_pair.pair_key] == RESOLUTION_DECISION_PROPOSED


def test_max_pairs_is_a_hard_ceiling_on_spend(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """Each pair is a paid call, so the caller's ceiling is not advisory."""

    run = _run_for(db_session, project)
    pairs = [_queued_pair(db_session, project, run) for _ in range(5)]
    db_session.commit()
    asked = _judge(
        monkeypatch,
        {p.pair_key: PairResolution(DISTINCT, 0.99) for p in pairs},
    )

    result = drain_review_backlog_with_judge(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        max_pairs=2,
        batch_size=2,
    )

    assert result.considered == 2
    assert sum(len(batch) for batch in asked) == 2


def test_a_settled_pair_is_never_paid_for_twice(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """Only pairs whose decision is still proposed are sent."""

    run = _run_for(db_session, project)
    settled = _queued_pair(db_session, project, run)
    decision = db_session.exec(
        select(EntityResolutionDecision).where(
            EntityResolutionDecision.pair_key == settled.pair_key
        )
    ).one()
    decision.status = RESOLUTION_DECISION_REJECTED
    db_session.add(decision)
    open_pair = _queued_pair(db_session, project, run)
    db_session.commit()

    asked = _judge(monkeypatch, {open_pair.pair_key: PairResolution(DISTINCT, 0.99)})
    result = drain_review_backlog_with_judge(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        max_pairs=10,
    )
    assert result.considered == 1
    assert asked == [{open_pair.pair_key}]


def test_a_missing_agent_stops_rather_than_spinning(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """No agent is a deployment state, not something to loop over the backlog on."""

    _queued_pair(db_session, project)
    db_session.commit()
    monkeypatch.setattr(judge_backlog, "run_llm_judge_pair_scores", lambda *a, **k: None)

    result = drain_review_backlog_with_judge(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        max_pairs=100,
    )
    assert result.batches == 1
    assert result.judged == 0
    assert result.errors and "no LLM judge agent" in result.errors[0]["error"]


def test_shared_document_slice_only_sends_co_occurring_pairs(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """Co-occurrence is the proxy for "there is something to reason over".

    An unrestricted 200-pair sample came back 69% still-unsure: the judge
    cannot identify two things it has no shared text for either. This slice is
    the one worth paying for, so it must not quietly include the rest.
    """

    run = _run_for(db_session, project)
    doc = uuid.uuid4()
    together = _queued_pair(db_session, project, run, source_documents=[doc])
    apart = _queued_pair(db_session, project, run, source_documents=None)
    db_session.commit()

    asked = _judge(
        monkeypatch,
        {
            together.pair_key: PairResolution(DISTINCT, 0.99),
            apart.pair_key: PairResolution(DISTINCT, 0.99),
        },
    )
    result = drain_review_backlog_with_judge(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        max_pairs=50,
        require_shared_source_document=True,
    )

    assert result.considered == 1
    assert asked == [{together.pair_key}]


def _run_for(db_session: Session, project: Project):
    contract = make_contract(db_session, project, entity_type_name="organization")
    run = make_run(db_session, project, contract)
    run.entity_type_name = "organization"
    db_session.add(run)
    db_session.flush()
    return run


def test_an_unsure_pair_is_not_re_judged_within_a_drain(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """An unsure verdict leaves the decision proposed -- and that must not
    put the pair back in the next batch, or the drain pays twice for the
    same answer and never reaches the rest of the backlog."""

    run = _run_for(db_session, project)
    unsure = _queued_pair(db_session, project, run)
    other = _queued_pair(db_session, project, run)
    db_session.commit()

    asked = _judge(
        monkeypatch,
        {
            unsure.pair_key: PairResolution(INSUFFICIENT_CONTEXT, 0.0),
            other.pair_key: PairResolution(DISTINCT, 0.99),
        },
    )
    result = drain_review_backlog_with_judge(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        max_pairs=50,
        batch_size=1,
    )

    assert result.considered == 2
    # Each pair asked exactly once, despite one staying proposed.
    assert sorted(k for batch in asked for k in batch) == sorted([unsure.pair_key, other.pair_key])


def _queued_pair(
    db_session: Session,
    project: Project,
    run=None,
    source_documents=None,
) -> EntityResolutionCandidate:
    """A review candidate with a proposed decision: the shape the queue holds."""

    if run is None:
        run = _run_for(db_session, project)
    made = []
    for _ in range(2):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Org {uuid.uuid4()}",
            mention_count=3,
            # Distinct docs per entity unless the caller pins a shared one.
            source_documents=list(source_documents) if source_documents else [uuid.uuid4()],
        )
        db_session.add(entity)
        made.append(entity)
    db_session.flush()
    a, b = made
    pair_key = ":".join(sorted([str(a.id), str(b.id)]))
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=pair_key,
        source_entity_id=a.id,
        candidate_entity_id=b.id,
        source_kind="test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_PROPOSED,
    )
    db_session.add(decision)
    db_session.flush()
    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=run.contract_id,
        contract_version=run.contract_version,
        entity_type_name="organization",
        pair_key=pair_key,
        source_entity_id=a.id,
        candidate_entity_id=b.id,
        source_kind="test",
        score=0.5,
        action=RESOLUTION_CANDIDATE_REVIEW,
        evidence={"outcome": INSUFFICIENT_CONTEXT, "confidence": 0.0},
        decision_id=decision.id,
    )
    db_session.add(candidate)
    db_session.flush()
    return candidate
