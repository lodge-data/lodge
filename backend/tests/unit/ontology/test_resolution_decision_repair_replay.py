from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import event
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution import decision_repair_replay
from backend.modules.ontology.resolution.decision_repair_replay import (
    ReplayScope,
    replayable_decision_ids,
)


def test_replay_honors_auto_distinct_from_governing_contract(
    db_session: Session,
    project: Project,
) -> None:
    source_run = _source_run(db_session, project, version=1)
    left = _entity(db_session, project, "Left")
    middle = _entity(db_session, project, "Middle")
    right = _entity(db_session, project, "Right")
    left_middle = _accepted_decision(db_session, project, source_run, left, middle, 0.99)
    middle_right = _accepted_decision(db_session, project, source_run, middle, right, 0.98)
    _auto_distinct_decision(db_session, project, source_run, left, right)

    retained, blocked = replayable_decision_ids(
        db_session,
        scope=ReplayScope.of_decision(left_middle),
        source_decision_ids=[left_middle.id, middle_right.id],
    )

    assert retained == [left_middle.id]
    assert blocked == [middle_right.id]


def test_replay_reconsiders_auto_distinct_from_another_contract(
    db_session: Session,
    project: Project,
) -> None:
    governing_run = _source_run(db_session, project, version=1)
    prior_run = _source_run(db_session, project, version=2)
    left = _entity(db_session, project, "Left")
    middle = _entity(db_session, project, "Middle")
    right = _entity(db_session, project, "Right")
    left_middle = _accepted_decision(db_session, project, governing_run, left, middle, 0.99)
    middle_right = _accepted_decision(db_session, project, governing_run, middle, right, 0.98)
    _auto_distinct_decision(db_session, project, prior_run, left, right)

    retained, blocked = replayable_decision_ids(
        db_session,
        scope=ReplayScope.of_decision(left_middle),
        source_decision_ids=[left_middle.id, middle_right.id],
    )

    assert retained == [left_middle.id, middle_right.id]
    assert blocked == []


def test_replay_streams_compact_columns_and_checks_cancellation(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    source_run = _source_run(db_session, project, version=1)
    left = _entity(db_session, project, "Left")
    middle = _entity(db_session, project, "Middle")
    right = _entity(db_session, project, "Right")
    left_middle = _accepted_decision(db_session, project, source_run, left, middle, 0.99)
    middle_right = _accepted_decision(db_session, project, source_run, middle, right, 0.98)
    _auto_distinct_decision(db_session, project, source_run, left, right)
    statements: list[str] = []

    def capture_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_statement)
    monkeypatch.setattr(decision_repair_replay, "_CHECKPOINT_INTERVAL", 1)
    checkpoints = 0

    def checkpoint() -> None:
        nonlocal checkpoints
        checkpoints += 1

    try:
        retained, blocked = replayable_decision_ids(
            db_session,
            scope=ReplayScope.of_decision(left_middle),
            source_decision_ids=[left_middle.id, middle_right.id],
            checkpoint=checkpoint,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture_statement)

    assert retained == [left_middle.id]
    assert blocked == [middle_right.id]
    assert checkpoints == 5
    decision_selects = [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith("SELECT")
        and "FROM entity_resolution_decisions" in statement
    ]
    assert len(decision_selects) == 3
    assert any("SELECT DISTINCT" in statement for statement in decision_selects)
    assert all(
        "entity_resolution_decisions.tenant_id" in statement for statement in decision_selects
    )
    assert all("source_entity_snapshot" not in statement for statement in decision_selects)
    assert all("candidate_entity_snapshot" not in statement for statement in decision_selects)


def _source_run(
    session: Session,
    project: Project,
    *,
    version: int,
) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=version,
        enabled=version == 1,
        strategy="deterministic_only",
        hard_identifier_namespaces=["source_id"],
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
        engine="learned_cross_encoder",
    )
    session.add(run)
    session.flush()
    return run


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _accepted_decision(
    session: Session,
    project: Project,
    run: EntityResolutionRun,
    left: Entity,
    right: Entity,
    confidence: float,
) -> EntityResolutionDecision:
    decision = _decision(
        project,
        run,
        left,
        right,
        status=RESOLUTION_DECISION_ACCEPTED,
        outcome="same_entity",
        confidence=confidence,
    )
    session.add(decision)
    session.flush()
    return decision


def _auto_distinct_decision(
    session: Session,
    project: Project,
    run: EntityResolutionRun,
    left: Entity,
    right: Entity,
) -> EntityResolutionDecision:
    decision = _decision(
        project,
        run,
        left,
        right,
        status=RESOLUTION_DECISION_REJECTED,
        outcome="distinct",
        confidence=0.99,
    )
    session.add(decision)
    session.flush()
    return decision


def _decision(
    project: Project,
    run: EntityResolutionRun,
    left: Entity,
    right: Entity,
    *,
    status: str,
    outcome: str,
    confidence: float,
) -> EntityResolutionDecision:
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={
            "id": str(right.id),
            "canonical_name": right.canonical_name,
        },
        source_kind="learned_cross_encoder",
        evidence_label=outcome,
        evidence_value=str(confidence),
        status=status,
        resolution_run_id=run.id,
        protected=False,
        winner_entity_id=left.id if status == RESOLUTION_DECISION_ACCEPTED else None,
        retired_entity_id=right.id if status == RESOLUTION_DECISION_ACCEPTED else None,
        predicted_outcome=outcome,
        predicted_confidence=confidence,
        resolved_outcome=outcome,
        resolution_disposition="auto_applied",
        decided_at=datetime.now(timezone.utc),
    )
