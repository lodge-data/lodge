from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.review_actions import (
    MAX_REVIEW_ACTION_BATCH_ROWS,
    import_review_action_rows,
    plan_review_action_rows_from_model_evidence,
)
from backend.tests.support.database_roles import system_scope
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    make_entity,
    make_review_candidate,
)

pytestmark = pytest.mark.unit


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _decision(
    db_session: Session,
    project: Project,
    left: Entity,
    right: Entity,
    *,
    status: str = RESOLUTION_DECISION_PROPOSED,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted([str(left.id), str(right.id)])),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="review_package",
        evidence_label="review_package",
        evidence_value="test",
        status=status,
    )
    db_session.add(decision)
    db_session.flush()
    return decision


def test_review_action_import_dry_run_does_not_mutate(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    left = _entity(db_session, project, "Acme")
    right = _entity(db_session, project, "Acme Inc")
    decision = _decision(db_session, project, left, right)
    action_plan = tmp_path / "actions.jsonl"
    _write_jsonl(
        action_plan,
        [
            {
                "package_id": "pkg-1",
                "decision_id": str(decision.id),
                "action": "reject_decision",
                "entity_type": "organization",
                "note": "not the same org",
            }
        ],
    )

    rows = [json.loads(line) for line in action_plan.read_text(encoding="utf-8").splitlines()]
    result = import_review_action_rows(
        db_session,
        rows=rows,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert result.verdict == "dry_run_pass"
    assert result.stats["valid"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_PROPOSED


def test_review_action_import_applies_reject(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    left = _entity(db_session, project, "Acme")
    right = _entity(db_session, project, "Acme Inc")
    decision = _decision(db_session, project, left, right)
    action_plan = tmp_path / "actions.jsonl"
    _write_jsonl(
        action_plan,
        [
            {
                "package_id": "pkg-1",
                "decision_id": str(decision.id),
                "action": "reject_decision",
                "entity_type": "organization",
                "note": "different company",
            }
        ],
    )

    rows = [json.loads(line) for line in action_plan.read_text(encoding="utf-8").splitlines()]
    result = import_review_action_rows(
        db_session,
        rows=rows,
        project_id=project.id,
        tenant_id=project.tenant_id,
        apply=True,
        batch_id="batch-1",
    )

    assert result.verdict == "applied"
    assert result.stats["applied"] == 1
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True
    assert "package=pkg-1" in (decision.decision_note or "")
    assert "batch-1" in (decision.decision_note or "")


def test_review_action_import_applies_accept(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    keeper = _entity(db_session, project, "Acme")
    duplicate = _entity(db_session, project, "Acme Inc")
    decision = _decision(db_session, project, keeper, duplicate)
    action_plan = tmp_path / "actions.jsonl"
    _write_jsonl(
        action_plan,
        [
            {
                "package_id": "pkg-1",
                "decision_id": str(decision.id),
                "action": "accept_decision",
                "entity_type": "organization",
                "keeper_entity_id": str(keeper.id),
                "note": "same company",
            }
        ],
    )

    rows = [json.loads(line) for line in action_plan.read_text(encoding="utf-8").splitlines()]
    # Applying a merge folds profile edits, an admitted write the fixture's
    # guest principal is refused, so apply as the resolution worker does.
    with system_scope(db_session):
        result = import_review_action_rows(
            db_session,
            rows=rows,
            project_id=project.id,
            tenant_id=project.tenant_id,
            apply=True,
            batch_id="batch-1",
        )

    assert result.verdict == "applied"
    db_session.refresh(decision)
    db_session.refresh(keeper)
    assert decision.status == RESOLUTION_DECISION_ACCEPTED
    assert decision.winner_entity_id == keeper.id
    assert decision.retired_entity_id == duplicate.id
    # The duplicate is archived behind the keeper, not deleted.
    db_session.refresh(duplicate)
    assert duplicate.archived_at is not None


def test_review_action_import_requires_proposed_status(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    left = _entity(db_session, project, "Acme")
    right = _entity(db_session, project, "Acme Inc")
    decision = _decision(db_session, project, left, right, status=RESOLUTION_DECISION_REJECTED)
    action_plan = tmp_path / "actions.jsonl"
    _write_jsonl(
        action_plan,
        [
            {
                "package_id": "pkg-1",
                "decision_id": str(decision.id),
                "action": "reject_decision",
                "entity_type": "organization",
            }
        ],
    )

    rows = [json.loads(line) for line in action_plan.read_text(encoding="utf-8").splitlines()]
    result = import_review_action_rows(
        db_session,
        rows=rows,
        project_id=project.id,
        tenant_id=project.tenant_id,
        apply=True,
    )

    assert result.verdict == "fail"
    assert result.stats["applied"] == 0
    assert "expected proposed" in result.errors[0]["error"]


def test_review_action_import_rejects_keeper_outside_pair(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    left = _entity(db_session, project, "Acme")
    right = _entity(db_session, project, "Acme Inc")
    other = _entity(db_session, project, "Other")
    decision = _decision(db_session, project, left, right)
    action_plan = tmp_path / "actions.jsonl"
    _write_jsonl(
        action_plan,
        [
            {
                "package_id": "pkg-1",
                "decision_id": str(decision.id),
                "action": "accept_decision",
                "entity_type": "organization",
                "keeper_entity_id": str(other.id),
            }
        ],
    )

    rows = [json.loads(line) for line in action_plan.read_text(encoding="utf-8").splitlines()]
    result = import_review_action_rows(
        db_session,
        rows=rows,
        project_id=project.id,
        tenant_id=project.tenant_id,
        apply=True,
    )

    assert result.verdict == "fail"
    assert "keeper_entity_id is not an endpoint" in result.errors[0]["error"]


def test_review_action_import_rejects_unbounded_request_batches(
    db_session: Session,
    project: Project,
) -> None:
    rows = [
        {
            "package_id": f"pkg-{index}",
            "decision_id": str(uuid.uuid4()),
            "action": "reject_decision",
            "entity_type": "organization",
        }
        for index in range(MAX_REVIEW_ACTION_BATCH_ROWS + 1)
    ]

    result = import_review_action_rows(
        db_session,
        rows=rows,
        project_id=project.id,
        tenant_id=project.tenant_id,
        apply=True,
    )

    assert result.verdict == "fail"
    assert "maximum" in result.errors[0]["error"]


def test_review_action_plan_uses_high_confidence_model_verdicts(
    db_session: Session,
    project: Project,
) -> None:
    keeper = make_entity(db_session, project, "Acme", entity_type="organization")
    duplicate = make_entity(
        db_session,
        project,
        "Acme Inc",
        entity_type="organization",
    )
    make_review_candidate(
        db_session,
        project,
        keeper,
        duplicate,
        adjudication={
            "state": "complete",
            "verdict": "merge",
            "confidence": 0.999,
            "keeper_entity_id": str(keeper.id),
            "rationale": "same registered organization",
        },
    )

    result = plan_review_action_rows_from_model_evidence(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        package_id="m3-plan",
        min_merge_confidence=0.995,
    )

    assert result.stats["planned"] == 1
    assert result.stats["accept_decision"] == 1
    assert result.actions[0]["package_id"] == "m3-plan"
    assert result.actions[0]["action"] == "accept_decision"
    assert result.actions[0]["keeper_entity_id"] == str(keeper.id)
    assert result.actions[0]["confidence"] == 0.999


def test_review_action_plan_skips_low_confidence_and_unsure_verdicts(
    db_session: Session,
    project: Project,
) -> None:
    left = make_entity(db_session, project, "Alpha", entity_type="organization")
    right = make_entity(db_session, project, "Alpha Lab", entity_type="organization")
    other_left = make_entity(db_session, project, "Beta", entity_type="organization")
    other_right = make_entity(db_session, project, "Beta Team", entity_type="organization")
    make_review_candidate(
        db_session,
        project,
        left,
        right,
        adjudication={"state": "complete", "verdict": "merge", "confidence": 0.7},
    )
    make_review_candidate(
        db_session,
        project,
        other_left,
        other_right,
        adjudication={"state": "complete", "verdict": "unsure", "confidence": 1.0},
    )

    result = plan_review_action_rows_from_model_evidence(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        min_merge_confidence=0.995,
    )

    assert result.actions == []
    assert result.stats["skipped_low_confidence"] == 1
    assert result.stats["skipped_unsure"] == 1
