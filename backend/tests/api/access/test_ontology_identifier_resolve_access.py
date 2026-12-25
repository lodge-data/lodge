"""Identifier resolution applies entity-read visibility, branch scope and audit."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import identifier_resolve
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.api.misc.identifier_resolve_helpers import (
    _claim,
    _items,
    _merge,
    _resolve,
    _team,
)
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _viewer(db_session: Session, project: Project, normal_user: User) -> None:
    join_organization(db_session, normal_user, project.tenant_id)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )


def _restrict(db_session: Session, project: Project, *entities: Entity):
    """Records only holders of the ``staff`` key may read."""

    defined = define_dimension(db_session, project, "team_access", ["staff"])
    for entity in entities:
        # The fixture session cannot reload a record it may no longer read.
        db_session.refresh(entity)
        db_session.expunge(entity)
        restrict_entity(db_session, defined, entity.id, "staff")
    db_session.commit()
    return defined


def test_an_entity_the_caller_cannot_read_is_unresolved_until_cleared(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    _viewer(db_session, project, normal_user)
    hidden = _team(db_session, project, "Hidden")
    shown = _team(db_session, project, "Shown")
    _claim(db_session, project, hidden, "1")
    _claim(db_session, project, shown, "2")
    db_session.commit()
    defined = _restrict(db_session, project, hidden)

    items = _items(_resolve(user_client, project, ["1", "2"]))

    assert items["1"]["status"] == "unresolved"
    assert items["1"]["reason"] == "no_live_match"
    assert items["1"]["matches"] == []
    assert items["2"]["status"] == "resolved"

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = _items(_resolve(user_client, project, ["1"]))["1"]
    assert cleared["status"] == "resolved"
    assert cleared["matches"][0]["entity_id"] == str(hidden.id)


def test_a_survivor_hidden_from_the_caller_hides_its_merged_members_too(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    _viewer(db_session, project, normal_user)
    survivor = _team(db_session, project, "Hidden survivor")
    member = _team(db_session, project, "Member")
    _claim(db_session, project, member, "103361")
    _merge(db_session, project, [(survivor, member)])
    _restrict(db_session, project, survivor)

    response = _resolve(user_client, project, ["103361"])

    assert _items(response)["103361"]["status"] == "unresolved"
    assert "Hidden survivor" not in response.text
    assert str(survivor.id) not in response.text


def test_branch_claims_resolve_only_inside_their_branch(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="ids")
    db_session.add(branch)
    db_session.commit()
    entity = _team(db_session, project, "Main team")
    _claim(db_session, project, entity, "main-id")
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, entity, resource_kind="entity", display_name=entity.canonical_name
        )
        working_id = str(working.id)
        _claim(db_session, project, working, "branch-id", branch_id=branch.id)
        db_session.commit()
    headers = {"X-Lodge-Branch-Id": str(branch.id)}

    on_main = _items(_resolve(admin_client, project, ["main-id", "branch-id"]))
    in_branch = _items(_resolve(admin_client, project, ["main-id", "branch-id"], headers=headers))

    assert on_main["main-id"]["matches"][0]["entity_id"] == str(entity.id)
    assert on_main["branch-id"]["status"] == "unresolved"
    # Inside the branch, the Main claim follows the entity to the branch's copy.
    assert in_branch["branch-id"]["matches"][0]["entity_id"] == working_id
    assert in_branch["main-id"]["matches"][0]["entity_id"] == working_id
    assert in_branch["main-id"]["matches"][0]["matched_via"] == "direct"


def test_each_read_is_audited_as_an_entity_content_disclosure(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = _team(db_session, project, "Audited")
    _claim(db_session, project, entity, "8")
    db_session.commit()
    disclosures: list[dict] = []
    real = identifier_resolve.record_entity_content_disclosure

    def record(session, request, project_id, user, asset_type, asset_id, details):
        disclosures.append({"asset_type": asset_type, "details": details})
        return real(session, request, project_id, user, asset_type, asset_id, details)

    monkeypatch.setattr(identifier_resolve, "record_entity_content_disclosure", record)

    assert _resolve(admin_client, project, ["8", "9"]).status_code == 200

    assert disclosures == [
        {
            "asset_type": "ontology_entities",
            "details": {"value_count": 2, "resolved_count": 1},
        }
    ]


def test_a_hidden_merged_member_is_not_reported_and_is_not_evidence_alone(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    _viewer(db_session, project, normal_user)
    survivor = _team(db_session, project, "Survivor")
    open_member = _team(db_session, project, "Open member")
    marked_member = _team(db_session, project, "Hidden member")
    marked_only = _team(db_session, project, "Hidden only")
    _claim(db_session, project, open_member, "shared")
    _claim(db_session, project, marked_member, "shared")
    _claim(db_session, project, marked_only, "secret")
    _merge(
        db_session,
        project,
        [(survivor, open_member), (survivor, marked_member), (survivor, marked_only)],
    )
    defined = _restrict(db_session, project, marked_member, marked_only)

    response = _resolve(user_client, project, ["shared", "secret"])

    items = _items(response)
    assert items["shared"]["matches"][0]["merged_member_ids"] == [str(open_member.id)]
    assert items["secret"]["status"] == "unresolved"
    assert str(marked_member.id) not in response.text
    assert str(marked_only.id) not in response.text

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = _items(_resolve(user_client, project, ["shared", "secret"]))
    assert sorted(cleared["shared"]["matches"][0]["merged_member_ids"]) == sorted(
        [str(open_member.id), str(marked_member.id)]
    )
    assert cleared["secret"]["status"] == "resolved"
