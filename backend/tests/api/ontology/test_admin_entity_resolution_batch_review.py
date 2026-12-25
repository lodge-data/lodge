"""An agent reviews a resolution queue in batches: one graph revision per batch.

Accepting decisions one call at a time compiles and activates a revision per
call under a project-wide lock. The review-package import applies a whole
batch with one revision, validates every row before writing, and reports every
invalid row.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.revisions.revision_lifecycle import (
    revision_manifest_source_decision_ids,
)
from backend.modules.ontology.resolution.cannot_link_guard import PROTECTED_CANNOT_LINK_CODE
from backend.tests.api.branches.test_admin_entity_manual_merge import _accepted_decision
from backend.tests.api.ontology.test_admin_entity_cannot_link_override import _cannot_link
from backend.tests.unit.ontology.ontology_resolution_test_helpers import make_entity

pytestmark = pytest.mark.integration

_IMPORT = "/api/admin/entity-resolution-decisions/review-package-actions/import"


def _proposal(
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
        source_kind="test",
        evidence_label="review",
        evidence_value="same person",
        status=RESOLUTION_DECISION_PROPOSED,
    )
    session.add(decision)
    session.flush()
    return decision


def _accept(decision: EntityResolutionDecision, keeper: Entity) -> dict[str, str]:
    return {
        "package_id": "agent-review",
        "decision_id": str(decision.id),
        "action": "accept_decision",
        "keeper_entity_id": str(keeper.id),
        "note": "same birth date and employer",
    }


def _reject(decision: EntityResolutionDecision) -> dict[str, str]:
    return {
        "package_id": "agent-review",
        "decision_id": str(decision.id),
        "action": "reject_decision",
        "note": "different birth years",
    }


def _body(project: Project, actions: list[dict[str, str]], *, apply: bool) -> dict:
    return {"project_id": str(project.id), "apply": apply, "actions": actions}


def _decision_revisions(session: Session, project: Project) -> list[EntityGraphRevision]:
    return list(
        session.exec(
            select(EntityGraphRevision)
            .where(EntityGraphRevision.project_id == project.id)
            .where(EntityGraphRevision.source_kind == "entity_resolution_decision")
        ).all()
    )


def test_a_batch_of_accepts_and_rejects_applies_with_one_revision(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    keeper = make_entity(db_session, project, "Leo Harlan Orwick")
    first = make_entity(db_session, project, "L. H. Orwick")
    second = make_entity(db_session, project, "Orwick, Leo")
    stranger = make_entity(db_session, project, "Leo Orwick Jr.")
    merge_one = _proposal(db_session, project, keeper, first)
    merge_two = _proposal(db_session, project, second, keeper)
    distinct = _proposal(db_session, project, keeper, stranger)
    db_session.commit()
    actions = [_accept(merge_one, keeper), _accept(merge_two, keeper), _reject(distinct)]

    response = admin_client.post(_IMPORT, json=_body(project, actions, apply=True))

    assert response.status_code == 200, response.text
    payload = response.json()
    assert (payload["verdict"], payload["applied"], payload["errors"]) == ("applied", True, [])
    assert payload["stats"]["applied"] == 3
    db_session.expire_all()
    statuses = {
        row.id: row.status
        for row in db_session.exec(
            select(EntityResolutionDecision).where(
                col(EntityResolutionDecision.id).in_([merge_one.id, merge_two.id, distinct.id])
            )
        )
    }
    assert statuses == {
        merge_one.id: RESOLUTION_DECISION_ACCEPTED,
        merge_two.id: RESOLUTION_DECISION_ACCEPTED,
        distinct.id: RESOLUTION_DECISION_REJECTED,
    }
    [revision] = _decision_revisions(db_session, project)
    assert set(revision_manifest_source_decision_ids(revision)) == {merge_one.id, merge_two.id}


def test_a_row_naming_an_entity_another_row_retires_is_refused_before_any_write(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    keeper = make_entity(db_session, project, "Jock Garnet")
    middle = make_entity(db_session, project, "Jocob Garnetsen")
    tail = make_entity(db_session, project, "J. Garnetsen")
    retires_middle = _proposal(db_session, project, keeper, middle)
    names_middle = _proposal(db_session, project, middle, tail)
    db_session.commit()
    actions = [_accept(retires_middle, keeper), _accept(names_middle, middle)]

    response = admin_client.post(_IMPORT, json=_body(project, actions, apply=True))

    assert response.status_code == 200, response.text
    payload = response.json()
    assert (payload["verdict"], payload["applied"]) == ("fail", False)
    assert [error["line"] for error in payload["errors"]] == [2]
    assert str(middle.id) in payload["errors"][0]["error"]
    assert str(retires_middle.id) in payload["errors"][0]["error"]
    db_session.expire_all()
    for decision in (retires_middle, names_middle):
        assert (
            db_session.get(EntityResolutionDecision, decision.id).status
            == RESOLUTION_DECISION_PROPOSED
        )
    assert _decision_revisions(db_session, project) == []


def test_two_accepts_retiring_the_same_entity_are_both_reported(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    shared = make_entity(db_session, project, "Mirela Orwick")
    left_keeper = make_entity(db_session, project, "Mirela Pruskova")
    right_keeper = make_entity(db_session, project, "Mirela N. Orwick")
    left = _proposal(db_session, project, left_keeper, shared)
    right = _proposal(db_session, project, right_keeper, shared)
    db_session.commit()
    actions = [_accept(left, left_keeper), _accept(right, right_keeper)]

    response = admin_client.post(_IMPORT, json=_body(project, actions, apply=True))

    assert response.status_code == 200, response.text
    assert [error["line"] for error in response.json()["errors"]] == [1, 2]


def test_every_invalid_row_is_reported(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    rows = []
    for index in range(25):
        left = make_entity(db_session, project, f"Witness {index}")
        right = make_entity(db_session, project, f"Witness #{index}")
        decision = _proposal(db_session, project, left, right)
        decision.status = RESOLUTION_DECISION_REJECTED
        rows.append(_reject(decision))
    db_session.commit()

    response = admin_client.post(_IMPORT, json=_body(project, rows, apply=False))

    assert response.status_code == 200, response.text
    assert [error["line"] for error in response.json()["errors"]] == list(range(1, 26))


def test_a_batch_crossing_a_human_cannot_link_answers_409_and_changes_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    keeper = make_entity(db_session, project, "Lena Fox")
    member = make_entity(db_session, project, "Helena Fox")
    duplicate = make_entity(db_session, project, "L. Fox")
    unrelated_keeper = make_entity(db_session, project, "Rhea Payton")
    unrelated = make_entity(db_session, project, "R. Payton")
    joined = _accepted_decision(db_session, project, keeper, member)
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[joined.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    blocked = _proposal(db_session, project, duplicate, keeper)
    human = _cannot_link(db_session, project, duplicate, member)
    fine = _proposal(db_session, project, unrelated_keeper, unrelated)
    db_session.commit()
    actions = [_accept(fine, unrelated_keeper), _accept(blocked, keeper)]

    response = admin_client.post(_IMPORT, json=_body(project, actions, apply=True))

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == PROTECTED_CANNOT_LINK_CODE
    assert [item["decision_id"] for item in detail["conflicts"]] == [str(human.id)]
    db_session.expire_all()
    for decision in (fine, blocked):
        assert (
            db_session.get(EntityResolutionDecision, decision.id).status
            == RESOLUTION_DECISION_PROPOSED
        )
    assert db_session.get(Entity, unrelated.id).archived_at is None


def test_an_unknown_action_is_refused_by_the_request_schema(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    left = make_entity(db_session, project, "Cleo Sharrow")
    right = make_entity(db_session, project, "Cleo L. Sharrow")
    decision = _proposal(db_session, project, left, right)
    db_session.commit()
    row = {**_reject(decision), "action": "merge"}

    response = admin_client.post(_IMPORT, json=_body(project, [row], apply=False))

    assert response.status_code == 422, response.text


def test_an_agent_batch_records_the_connection_that_decided(
    client: TestClient, admin_user: User, db_session: Session, project: Project
) -> None:
    keeper = make_entity(db_session, project, "Dorian Farrow")
    duplicate = make_entity(db_session, project, "Dorian W. Farrow")
    decision = _proposal(db_session, project, keeper, duplicate)
    db_session.commit()
    issued = issue_api_key(
        db_session,
        name="MCP: Claude",
        created_by=admin_user.id,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        scopes=["read:resolution", "write:resolution"],
        project_ids=[project.id],
    )
    db_session.commit()
    headers = {"Authorization": f"Bearer {issued.plaintext}"}

    response = client.post(
        _IMPORT,
        json=_body(project, [_accept(decision, keeper)], apply=True),
        headers=headers,
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    stored = db_session.get(EntityResolutionDecision, decision.id)
    assert stored.status == RESOLUTION_DECISION_ACCEPTED
    assert stored.decided_by == admin_user.id
    assert stored.decided_via == "MCP: Claude"


def test_the_batch_review_is_an_agent_tool_with_resolution_write_scope() -> None:
    from backend.api.mcp.tools import build_tools
    from backend.api.public_openapi import build_public_openapi
    from backend.main import app

    tool = build_tools(build_public_openapi(app.openapi()))["import_review_package_actions"]

    assert set(tool.scopes) == {"read:resolution", "write:resolution"}
    assert tool.project_scoped
    row_schema = tool.definition["inputSchema"]["$defs"]["ReviewPackageActionRow"]
    assert row_schema["properties"]["action"]["enum"] == ["accept_decision", "reject_decision"]
