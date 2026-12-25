"""A person's merge or cannot-link changes only through another person's decision.

Guarantee G4 (docs/shared-ontology.md): no resolution run, reset, branch merge
or agent overrides a human resolution decision. A human decision is accepted
or rejected, protected, and not ``auto_applied``. Each test puts one in force
and drives one of the paths that used to replace it.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.agent import ontology_correction_tool as correction_tool
from backend.core.agent.ontology_correction_tool import CorrectOntologyRecordsTool
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    AUTO_APPLIED_DISPOSITION,
    HUMAN_PAIR_GUARD,
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_candidate_decisions,
)
from backend.modules.ontology.identity_resolution.types_identifiers import pair_key
from backend.modules.ontology.resolution.cannot_link_guard import (
    PROTECTED_CANNOT_LINK_CODE,
    ProtectedCannotLinkError,
)
from backend.modules.ontology.resolution.decisions import (
    InvalidResolutionDecisionError,
    accept_decision,
    record_manual_merge_decision,
    reject_decision,
)
from backend.modules.ontology.resolution.helpers import entity_snapshot
from backend.tests.integration.branches.test_layered_merge_graph_revisions import (
    _build_world,
    _merge,
    _person,
)
from backend.tests.integration.branches.test_layered_merge_resolution_history import _decision
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.unit.ontology.test_ontology_correction_tool import _auth, _context, _types
from backend.tests.unit.ontology.test_ontology_correction_tool import _entity as _tool_entity

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _row(
    project: Project,
    left: Entity,
    right: Entity,
    *,
    status: str,
    protected: bool,
    disposition: str | None,
    entity_type_name: str | None = None,
) -> EntityResolutionDecision:
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name or left.entity_type,
        pair_key=pair_key(left.id, right.id),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot=entity_snapshot(left),
        candidate_entity_snapshot=entity_snapshot(right),
        source_kind="manual",
        evidence_label="review",
        evidence_value="reviewed",
        status=status,
        protected=protected,
        resolution_disposition=disposition,
    )


def _cannot_link(
    session: Session, project: Project, left: Entity, right: Entity
) -> EntityResolutionDecision:
    decision = _row(
        project,
        left,
        right,
        status=RESOLUTION_DECISION_REJECTED,
        protected=True,
        disposition="manual",
    )
    session.add(decision)
    session.commit()
    return decision


def _guard_triggers(session: Session, state: str) -> None:
    with schema_owner(session):
        for suffix in ("insert", "update"):
            session.execute(
                text(
                    f"ALTER TABLE entity_resolution_decisions "
                    f"{state} TRIGGER {HUMAN_PAIR_GUARD}_{suffix}"
                )
            )


def _pair_rows(session: Session, project: Project, pair: str) -> list[EntityResolutionDecision]:
    session.expire_all()
    return list(
        session.exec(
            select(EntityResolutionDecision)
            .where(col(EntityResolutionDecision.project_id) == project.id)
            .where(col(EntityResolutionDecision.pair_key) == pair)
            .execution_options(include_all_project_branches=True)
        )
    )


def test_a_wildcard_run_links_to_a_person_cannot_link_instead_of_writing_a_twin(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Jorin Wexcombe")
    right = _entity(db_session, project, "J. Wexcombe")
    human = _cannot_link(db_session, project, left, right)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
    )
    db_session.add(run)
    db_session.flush()
    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        pair_key=human.pair_key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="learned_pair",
        score=0.99,
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        explanation="the model is sure",
        evidence={"outcome": "same_entity"},
    )
    db_session.add(candidate)
    db_session.commit()

    written = _write_candidate_decisions(
        db_session, run=run, candidates=[candidate], actor_id=None, apply_auto_merge=True
    )
    db_session.commit()

    assert written == 1
    db_session.refresh(candidate)
    assert candidate.decision_id == human.id
    rows = _pair_rows(db_session, project, human.pair_key)
    assert [(row.id, row.status, row.protected) for row in rows] == [
        (human.id, RESOLUTION_DECISION_REJECTED, True)
    ]


def test_the_database_refuses_a_twin_of_a_person_decision(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Ada Park")
    right = _entity(db_session, project, "A. Park")
    human = _cannot_link(db_session, project, left, right)

    twin = _row(
        project,
        left,
        right,
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        disposition=AUTO_APPLIED_DISPOSITION,
        entity_type_name="*",
    )
    with pytest.raises(IntegrityError, match=str(human.id)):
        with db_session.begin_nested():
            db_session.add(twin)
            db_session.flush()
    db_session.rollback()

    # The person's own row stays writable: a later human decision replaces it.
    db_session.execute(
        text("UPDATE entity_resolution_decisions SET status = 'accepted' WHERE id = :id"),
        {"id": human.id},
    )
    assert [row.status for row in _pair_rows(db_session, project, human.pair_key)] == [
        RESOLUTION_DECISION_ACCEPTED
    ]


def test_a_rejection_is_always_protected(db_session: Session, project: Project) -> None:
    left = _entity(db_session, project, "Maya Chen")
    right = _entity(db_session, project, "M. Chen")
    proposal = _row(
        project, left, right, status=RESOLUTION_DECISION_PROPOSED, protected=False, disposition=None
    )
    db_session.add(proposal)
    db_session.commit()

    rejected = reject_decision(
        db_session, decision_id=proposal.id, tenant_id=project.tenant_id, actor_id=None
    )

    assert rejected.status == RESOLUTION_DECISION_REJECTED
    assert rejected.protected is True


def test_accepting_a_legacy_twin_of_a_person_cannot_link_is_refused(
    db_session: Session, project: Project
) -> None:
    left = _entity(db_session, project, "Omar Diaz")
    right = _entity(db_session, project, "O. Diaz")
    human = _cannot_link(db_session, project, left, right)
    # Twins written before the guard trigger existed are still in databases.
    _guard_triggers(db_session, "DISABLE")
    legacy = _row(
        project,
        left,
        right,
        status=RESOLUTION_DECISION_PROPOSED,
        protected=False,
        disposition=None,
        entity_type_name="*",
    )
    db_session.add(legacy)
    db_session.flush()
    _guard_triggers(db_session, "ENABLE")
    db_session.commit()

    with pytest.raises(InvalidResolutionDecisionError, match=str(human.id)):
        accept_decision(
            db_session,
            decision_id=legacy.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=left.id,
            actor_id=None,
        )
    db_session.rollback()
    assert db_session.get(Entity, right.id).archived_at is None
    db_session.refresh(human)
    assert human.status == RESOLUTION_DECISION_REJECTED


def test_a_manual_merge_without_an_override_names_the_cannot_link(
    db_session: Session, project: Project
) -> None:
    duplicate = _entity(db_session, project, "Lee Ortiz")
    keeper = _entity(db_session, project, "L. Ortiz")
    human = _cannot_link(db_session, project, duplicate, keeper)

    with pytest.raises(ProtectedCannotLinkError) as raised:
        record_manual_merge_decision(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            duplicate_entity=duplicate,
            keeper_entity=keeper,
        )

    detail = raised.value.detail()
    assert detail["code"] == PROTECTED_CANNOT_LINK_CODE
    assert [conflict["decision_id"] for conflict in detail["conflicts"]] == [str(human.id)]
    db_session.rollback()
    db_session.refresh(human)
    assert (human.status, human.protected) == (RESOLUTION_DECISION_REJECTED, True)


@pytest.mark.asyncio
async def test_an_agent_correction_cannot_merge_across_a_person_cannot_link(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # What an agent may see is record admission's concern, covered by
    # test_ontology_correction_tool; here both entities are plainly visible.
    monkeypatch.setattr(correction_tool, "agent_hidden_ids", lambda *_a, **_k: set())
    monkeypatch.setattr(correction_tool, "agent_withheld_fields", lambda *_a, **_k: {})
    _types(db_session, project)
    duplicate = _tool_entity(db_session, project, "facility", "Reyes Plant")
    keeper = _tool_entity(db_session, project, "facility", "Reyes Plant North")
    human = _cannot_link(db_session, project, duplicate, keeper)

    tool = CorrectOntologyRecordsTool(
        session_factory, project.id, user_id=admin_user.id, auth_user=_auth(admin_user)
    )
    tool.set_invocation_context(_context(db_session, project, admin_user))
    result = await tool.execute(
        {
            "entity_merges": [
                {
                    "keeper_entity_id": str(keeper.id),
                    "victim_entity_id": str(duplicate.id),
                    "evidence": "The agent believes these are one facility.",
                }
            ]
        }
    )

    assert result["ok"] is False
    assert str(human.id) in result["error"]
    db_session.expire_all()
    assert db_session.get(Entity, duplicate.id).archived_at is None
    assert db_session.get(EntityResolutionDecision, human.id).status == RESOLUTION_DECISION_REJECTED


def test_a_branch_merge_cannot_carry_a_twin_over_a_person_cannot_link(
    db_session: Session, project: Project
) -> None:
    world = _build_world(db_session, project)
    rival = _person(project, "Gamma Rival", "0000-0002-1825-9997")
    db_session.add(rival)
    db_session.flush()
    held = _decision(project, world.keeper.id, rival.id, status="rejected")
    db_session.add(held)
    db_session.commit()
    with selected_branch_scope(world.branch.id):
        twin = _decision(project, world.keeper.id, rival.id, status="accepted")
        twin.entity_type_name = "*"
        db_session.add(twin)
        db_session.commit()

    with pytest.raises(ValueError, match="branch checks failed"):
        _merge(db_session, world.branch)
    db_session.rollback()

    main = [
        (row.id, row.status)
        for row in _pair_rows(db_session, project, held.pair_key)
        if row.project_branch_id is None
    ]
    assert main == [(held.id, RESOLUTION_DECISION_REJECTED)]
