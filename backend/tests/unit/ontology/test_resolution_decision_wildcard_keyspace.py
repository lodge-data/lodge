"""Manual decision paths and the wildcard ('*') decision keyspace.

Automated wildcard-contract runs stamp EntityResolutionDecision rows with
entity_type_name '*' while manual paths historically used the concrete type;
the pair-unique key includes entity_type_name, so a concrete-only lookup can
miss the '*' row and duplicate or re-open an already-decided pair.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.modules.ontology.resolution.helpers as resolution_helpers
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    HUMAN_PAIR_GUARD,
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.cannot_link_guard import CannotLinkOverride
from backend.modules.ontology.resolution.decisions import (
    InvalidResolutionDecisionError,
    accept_decision,
    list_decisions,
    record_manual_merge_decision,
    resolution_pair_key,
)
from backend.tests.support.owner_privileges import schema_owner


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _wildcard_contract(db_session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        activation_gate_config={"enabled": True},
    )
    db_session.add(contract)
    db_session.flush()
    return contract


def _wildcard_decision(
    db_session: Session,
    project: Project,
    *,
    left: Entity,
    right: Entity,
    status: str,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        pair_key=resolution_pair_key(left.id, right.id),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot=resolution_helpers.entity_snapshot(left),
        candidate_entity_snapshot=resolution_helpers.entity_snapshot(right),
        source_kind="learned_pair",
        evidence_label="m3",
        evidence_value="wildcard-run decision",
        status=status,
        protected=status == RESOLUTION_DECISION_ACCEPTED,
    )
    db_session.add(decision)
    db_session.flush()
    return decision


def _guard_triggers(db_session: Session, state: str) -> None:
    with schema_owner(db_session):
        for suffix in ("insert", "update"):
            db_session.execute(
                text(
                    f"ALTER TABLE entity_resolution_decisions "
                    f"{state} TRIGGER {HUMAN_PAIR_GUARD}_{suffix}"
                )
            )


def test_decision_for_pair_finds_wildcard_stamped_row(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")
    decision = _wildcard_decision(db_session, project, left=left, right=right, status="proposed")

    found = resolution_helpers.decision_for_pair(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=resolution_pair_key(left.id, right.id),
    )

    assert found is not None
    assert found.id == decision.id


def test_protected_correction_governs_accepted_legacy_twin(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")
    _wildcard_decision(
        db_session,
        project,
        left=left,
        right=right,
        status=RESOLUTION_DECISION_ACCEPTED,
    )
    corrected = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=resolution_pair_key(left.id, right.id),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot=resolution_helpers.entity_snapshot(left),
        candidate_entity_snapshot=resolution_helpers.entity_snapshot(right),
        source_kind="operator_repair",
        evidence_label="repair",
        evidence_value="distinct people",
        status=RESOLUTION_DECISION_REJECTED,
        protected=True,
    )
    # Two human decisions for one pair predate the guard trigger, which now
    # refuses a second; the legacy pair is written with it off.
    _guard_triggers(db_session, "DISABLE")
    db_session.add(corrected)
    db_session.flush()
    _guard_triggers(db_session, "ENABLE")

    found = resolution_helpers.decision_for_pair(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=resolution_pair_key(left.id, right.id),
    )

    assert found is not None
    assert found.id == corrected.id


def test_manual_merge_guard_sees_accepted_wildcard_decision(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")
    _wildcard_decision(
        db_session,
        project,
        left=left,
        right=right,
        status=RESOLUTION_DECISION_ACCEPTED,
    )

    with pytest.raises(InvalidResolutionDecisionError, match="already been accepted"):
        record_manual_merge_decision(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            duplicate_entity=left,
            keeper_entity=right,
        )


def test_manual_decision_joins_governing_wildcard_keyspace(
    db_session: Session, project: Project
) -> None:
    # New manual decisions in a wildcard-governed project are written under
    # '*' so automated and reviewed decisions share one pair-unique keyspace.
    _wildcard_contract(db_session, project)
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")

    decision = record_manual_merge_decision(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        duplicate_entity=left,
        keeper_entity=right,
    )

    assert decision.entity_type_name == "*"
    assert decision.source_entity_snapshot["entity_type"] == "person"


def test_manual_merge_preserves_scored_rejection_as_training_correction(
    db_session: Session, project: Project
) -> None:
    _wildcard_contract(db_session, project)
    duplicate = _entity(db_session, project, "Jorin Wexcombe")
    keeper = _entity(db_session, project, "J. Wexcombe")
    rejected = _wildcard_decision(
        db_session,
        project,
        left=duplicate,
        right=keeper,
        status=RESOLUTION_DECISION_REJECTED,
    )
    rejected.protected = True
    rejected.predicted_outcome = "distinct"
    rejected.predicted_confidence = 0.97
    rejected.prediction_metadata = {"model": "m3-v148"}
    db_session.add(rejected)
    reviewer = User(email="reviewer@test.local", display_name="reviewer", is_active=True)
    db_session.add(reviewer)
    db_session.flush()

    proposed = record_manual_merge_decision(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        duplicate_entity=duplicate,
        keeper_entity=keeper,
        note="Operator confirmed both records describe the same person.",
        override=CannotLinkOverride(actor_id=reviewer.id, decision_ids=frozenset({rejected.id})),
    )
    accepted = accept_decision(
        db_session,
        decision_id=proposed.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=keeper.id,
        actor_id=None,
    )

    assert proposed.id == rejected.id
    assert accepted.decision.predicted_outcome == "distinct"
    assert accepted.decision.predicted_confidence == 0.97
    assert accepted.decision.prediction_metadata == {"model": "m3-v148"}
    assert accepted.decision.resolved_outcome == "same_entity"
    assert accepted.decision.resolution_disposition == "corrected"


def test_manual_decision_keeps_concrete_keyspace_when_ungoverned(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")

    decision = record_manual_merge_decision(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        duplicate_entity=left,
        keeper_entity=right,
    )

    assert decision.entity_type_name == "person"


def test_list_decisions_concrete_filter_matches_wildcard_rows(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")
    decision = _wildcard_decision(db_session, project, left=left, right=right, status="proposed")

    rows = list_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
    )
    other_type_rows = list_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
    )

    assert [row.id for row in rows] == [decision.id]
    assert other_type_rows == []
