"""Integration test for skipping unchanged cannot-link pairs in cross-project resolution."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution.runs.run_maintenance as run_maintenance
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT, PairResolution
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.tests.support.cross_project_world import add_entity, add_project, add_type

pytestmark = pytest.mark.integration

LINK = "same_person_as"


@pytest.fixture(autouse=True)
def _skip_post_commit_vacuum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        run_maintenance, "maintain_committed_identity_resolution_run_tables", lambda _s: None
    )


def _run_once(
    session: Session,
    *,
    project: Project,
    target: Project,
    contract: EntityResolutionContract,
    session_factory,
) -> EntityResolutionRun:
    run = create_queued_resolution_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        actor_id=project.owner_id,
        apply_auto_merge=True,
        cross_project={
            "target_project_id": str(target.id),
            "link_relationship_type": LINK,
            "source_entity_type": "person",
        },
    )
    session.commit()
    execute_queued_resolution_run(session, run_id=run.id, progress_session_factory=session_factory)
    session.expire_all()
    loaded = session.get(EntityResolutionRun, run.id)
    assert loaded is not None
    return loaded


def test_unchanged_cannot_link_pairs_are_skipped_and_rejudged_after_entity_edit(
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
) -> None:
    calls: list[tuple[str, str]] = []

    def decide(left: Entity, right: Entity) -> PairResolution:
        calls.append((left.canonical_name, right.canonical_name))
        return PairResolution(DISTINCT, 0.95, "different people")

    install_fake_adjudicator(decide)
    target_project = add_project(db_session, project.owner_id, "Target Roster")
    add_type(db_session, project, name=LINK, to_project=target_project, to_type="person")
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={"blocking_rules": ["canonical_name_normalized", "name_trigram"]},
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    db_session.add(contract)
    source_entity = add_entity(db_session, project, "Alex Kim", "person")
    target_entity = add_entity(db_session, target_project, "Alex Kims", "person")
    db_session.commit()

    # Run 1: scores the blocked pair and persists a cannot_link candidate.
    first = _run_once(
        db_session,
        project=project,
        target=target_project,
        contract=contract,
        session_factory=session_factory,
    )
    assert first.status == RESOLUTION_RUN_COMPLETED, first.error_text
    assert first.counts["adjudicated_pairs"] == 1
    assert first.counts["cannot_link_pairs"] == 1
    assert len(calls) == 1

    # Run 2: neither record changed -> pair is skipped without calling the adjudicator.
    second = _run_once(
        db_session,
        project=project,
        target=target_project,
        contract=contract,
        session_factory=session_factory,
    )
    assert second.status == RESOLUTION_RUN_COMPLETED, second.error_text
    assert second.counts["adjudicated_pairs"] == 0
    assert second.counts["skipped_decided_or_in_review_pairs"] == 1
    assert len(calls) == 1

    # Run 3: editing an endpoint advances updated_at past the prior candidate -> re-adjudicated.
    refreshed_target = db_session.get(Entity, target_entity.id)
    assert refreshed_target is not None
    refreshed_target.properties = {"school": "Duke"}
    refreshed_target.updated_at = utcnow() + timedelta(seconds=5)
    db_session.add(refreshed_target)
    db_session.commit()

    third = _run_once(
        db_session,
        project=project,
        target=target_project,
        contract=contract,
        session_factory=session_factory,
    )
    assert third.status == RESOLUTION_RUN_COMPLETED, third.error_text
    assert third.counts["adjudicated_pairs"] == 1
    assert third.counts["skipped_decided_or_in_review_pairs"] == 0
    assert len(calls) == 2
    assert source_entity.id is not None
