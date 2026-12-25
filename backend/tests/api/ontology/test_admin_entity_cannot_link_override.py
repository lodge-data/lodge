"""Only a signed-in person can merge across, or discard, a person's resolution decisions.

A manual merge that would break a human cannot-link answers 409 naming each
decision; the person may repeat it naming those decisions, and the override is
audited. An API key (an agent acting for its owner) can do neither, nor confirm
a restart that discards human decisions.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    RESOLUTION_DECISION_SUPERSEDED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.ontology.resolution.cannot_link_guard import PROTECTED_CANNOT_LINK_CODE
from backend.tests.api.branches.test_admin_entity_manual_merge import _accepted_decision, _entity
from backend.tests.api.ontology.test_admin_entity_resolution_runs_async import _contract

pytestmark = pytest.mark.integration

_DECISIONS = "/api/admin/entity-resolution-decisions"
_RUNS = "/api/admin/entity-resolution-runs"
_OVERRIDDEN = "entity.resolution.decision.cannot_link_overridden"


def _cannot_link(
    session: Session, project: Project, left: Entity, right: Entity
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=left.entity_type,
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="manual",
        evidence_label="review",
        evidence_value="two people",
        status=RESOLUTION_DECISION_REJECTED,
        protected=True,
        resolution_disposition="manual",
        decision_note="Different birth years.",
    )
    session.add(decision)
    session.flush()
    return decision


def _api_key_headers(session: Session, owner: User) -> dict[str, str]:
    from backend.modules.api_keys.service import issue_api_key

    issued = issue_api_key(
        session,
        name=f"agent-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}


def _merge(
    client: TestClient,
    project: Project,
    keeper: Entity,
    duplicate: Entity,
    override: list[uuid.UUID] | None = None,
    headers: dict[str, str] | None = None,
):
    return client.post(
        f"{_DECISIONS}/manual-merge",
        headers=headers or {},
        json={
            "project_id": str(project.id),
            "keeper_entity_id": str(keeper.id),
            "duplicate_entity_id": str(duplicate.id),
            "note": "The same person after all.",
            "override_cannot_link_decision_ids": [str(item) for item in override or []],
        },
    )


def _overrides(session: Session) -> list[DomainEvent]:
    session.expire_all()
    return list(session.exec(select(DomainEvent).where(col(DomainEvent.verb) == _OVERRIDDEN)))


def test_a_manual_merge_across_a_cannot_link_answers_409_naming_it(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Nora Blake")
    duplicate = _entity(db_session, project, "N. Blake")
    human = _cannot_link(db_session, project, duplicate, keeper)
    db_session.commit()

    response = _merge(admin_client, project, keeper, duplicate)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == PROTECTED_CANNOT_LINK_CODE
    [conflict] = detail["conflicts"]
    assert conflict["decision_id"] == str(human.id)
    assert conflict["decision_note"] == "Different birth years."
    assert sorted(conflict["entity_names"]) == ["N. Blake", "Nora Blake"]
    db_session.expire_all()
    assert db_session.get(Entity, duplicate.id).archived_at is None
    assert db_session.get(EntityResolutionDecision, human.id).status == RESOLUTION_DECISION_REJECTED
    assert _overrides(db_session) == []


def test_a_person_overrides_the_cannot_link_by_naming_it(
    admin_client: TestClient, admin_user: User, db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Ravi Shah")
    duplicate = _entity(db_session, project, "R. Shah")
    human = _cannot_link(db_session, project, duplicate, keeper)
    db_session.commit()

    response = _merge(admin_client, project, keeper, duplicate, override=[human.id])

    assert response.status_code == 200, response.text
    assert response.json()["decision"]["id"] == str(human.id)
    db_session.expire_all()
    decision = db_session.get(EntityResolutionDecision, human.id)
    assert decision.status == RESOLUTION_DECISION_ACCEPTED
    assert db_session.get(Entity, duplicate.id).archived_at is not None
    [event] = _overrides(db_session)
    assert event.actor_id == admin_user.id
    assert event.asset_id == human.id
    assert event.payload["superseded"] is False
    assert event.payload["prior"]["status"] == RESOLUTION_DECISION_REJECTED
    assert event.payload["override_note"] == "The same person after all."


def test_a_bulk_merge_supersedes_an_indirect_cannot_link_it_overrides(
    admin_client: TestClient, admin_user: User, db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Eli Moss")
    member = _entity(db_session, project, "Elijah Moss")
    duplicate = _entity(db_session, project, "E. Moss")
    # ``member`` is in ``keeper``'s component; a person kept it apart from ``duplicate``.
    joined = _accepted_decision(db_session, project, keeper, member)
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[joined.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    human = _cannot_link(db_session, project, duplicate, member)
    db_session.commit()
    body = {
        "project_id": str(project.id),
        "keeper_entity_id": str(keeper.id),
        "duplicate_entity_ids": [str(duplicate.id)],
        "canonical_name": "Eli Moss",
    }

    blocked = admin_client.post(f"{_DECISIONS}/manual-merge-bulk", json=body)
    assert blocked.status_code == 409, blocked.text
    assert [item["decision_id"] for item in blocked.json()["detail"]["conflicts"]] == [
        str(human.id)
    ]

    merged = admin_client.post(
        f"{_DECISIONS}/manual-merge-bulk",
        json={**body, "override_cannot_link_decision_ids": [str(human.id)]},
    )
    assert merged.status_code == 200, merged.text
    db_session.expire_all()
    superseded = db_session.get(EntityResolutionDecision, human.id)
    assert superseded.status == RESOLUTION_DECISION_SUPERSEDED
    assert superseded.decided_by == admin_user.id
    assert "Cannot-link overridden by a manual merge" in superseded.decision_note
    [event] = _overrides(db_session)
    assert (event.actor_id, event.payload["superseded"]) == (admin_user.id, True)


def test_accepting_a_proposal_across_a_component_cannot_link_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Lena Fox")
    member = _entity(db_session, project, "Helena Fox")
    duplicate = _entity(db_session, project, "L. Fox")
    joined = _accepted_decision(db_session, project, keeper, member)
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[joined.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    # The proposal predates the person's cannot-link against the keeper's member.
    proposal = _cannot_link(db_session, project, duplicate, keeper)
    proposal.status, proposal.protected, proposal.resolution_disposition = (
        RESOLUTION_DECISION_PROPOSED,
        False,
        None,
    )
    human = _cannot_link(db_session, project, duplicate, member)
    db_session.commit()

    response = admin_client.post(
        f"{_DECISIONS}/{proposal.id}/accept", json={"keeper_entity_id": str(keeper.id)}
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == PROTECTED_CANNOT_LINK_CODE
    assert [item["decision_id"] for item in detail["conflicts"]] == [str(human.id)]
    db_session.expire_all()
    assert db_session.get(Entity, duplicate.id).archived_at is None
    assert (
        db_session.get(EntityResolutionDecision, proposal.id).status == RESOLUTION_DECISION_PROPOSED
    )


def test_an_override_naming_a_decision_that_is_not_in_the_way_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Ana Ruiz")
    duplicate = _entity(db_session, project, "A. Ruiz")
    human = _cannot_link(db_session, project, duplicate, keeper)
    db_session.commit()

    response = _merge(admin_client, project, keeper, duplicate, override=[human.id, uuid.uuid4()])

    assert response.status_code == 409, response.text
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, human.id).status == RESOLUTION_DECISION_REJECTED
    assert db_session.get(Entity, duplicate.id).archived_at is None


def test_an_api_key_cannot_override_a_cannot_link(
    client: TestClient, admin_user: User, db_session: Session, project: Project
) -> None:
    keeper = _entity(db_session, project, "Kai Lund")
    duplicate = _entity(db_session, project, "K. Lund")
    human = _cannot_link(db_session, project, duplicate, keeper)
    db_session.commit()
    headers = _api_key_headers(db_session, admin_user)

    response = _merge(client, project, keeper, duplicate, override=[human.id], headers=headers)

    # The key boundary refuses first; the override itself also requires a person.
    assert response.status_code == 403, response.text
    db_session.expire_all()
    assert db_session.get(EntityResolutionDecision, human.id).status == RESOLUTION_DECISION_REJECTED


@pytest.fixture
def stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    calls: list[uuid.UUID] = []
    import backend.api.admin_entity.resolution_runs as routes

    monkeypatch.setattr(
        routes, "enqueue_entity_resolution_run", lambda *, run_id: calls.append(run_id)
    )
    return calls


def _restart(client: TestClient, project: Project, contract_id: uuid.UUID, **extra):
    return client.post(
        _RUNS,
        headers=extra.pop("headers", {}),
        json={
            "project_id": str(project.id),
            "contract_id": str(contract_id),
            "apply_auto_merge": True,
            "run_to_convergence": True,
            "restart_project_from_source": True,
            "restart_confirmation": "RESET_ALL_PROJECT_RESOLUTION_STATE",
            **extra,
        },
    )


def test_a_restart_discards_human_decisions_only_with_their_count_from_a_person(
    admin_client: TestClient,
    admin_user: User,
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
    stub_enqueue: list[uuid.UUID],
) -> None:
    install_fake_adjudicator()
    contract = _contract(db_session, project)
    left = _entity(db_session, project, "Ivo Petrov")
    right = _entity(db_session, project, "I. Petrov")
    _cannot_link(db_session, project, left, right)
    db_session.commit()

    stale = _restart(admin_client, project, contract.id, discard_human_decisions=0)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["human_decision_count"] == 1
    assert stub_enqueue == []

    by_key = _restart(
        admin_client,
        project,
        contract.id,
        discard_human_decisions=1,
        headers=_api_key_headers(db_session, admin_user),
    )
    assert by_key.status_code == 403, by_key.text
    assert stub_enqueue == []

    confirmed = _restart(admin_client, project, contract.id, discard_human_decisions=1)
    assert confirmed.status_code == 201, confirmed.text
    db_session.expire_all()
    run = db_session.get(EntityResolutionRun, uuid.UUID(confirmed.json()["id"]))
    assert run.metadata_json["requested"]["discard_human_decisions"] == 1
    assert stub_enqueue == [run.id]
