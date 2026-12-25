"""A person links only to live Main records, and a stale link names its replacement."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE, Entity
from backend.models.knowledge.identity_resolution_identity import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.permissions.data_access.explain import check_access
from backend.modules.permissions.data_access.work import WorkItem
from backend.tests.support.database_roles import owner_role, system_scope
from backend.tests.support.main_membership import create_branch

pytestmark = pytest.mark.integration


@pytest.fixture
def admin(admin_client: TestClient, admin_user, project: Project, db_session) -> TestClient:
    admin_user.tenant_id = project.tenant_id
    db_session.add(admin_user)
    db_session.commit()
    admin_client.headers["X-Tenant-ID"] = str(project.tenant_id)
    return admin_client


def _entity(
    session: Session, project: Project, name: str, entity_type: str = "staff_member"
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=1,
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


def _archive(session: Session, entity: Entity, reason: str | None = None) -> None:
    entity.archived_at = datetime.now(timezone.utc)
    entity.archived_reason = reason
    session.add(entity)
    session.flush()


def _branch_only(session: Session, project: Project, name: str) -> uuid.UUID:
    with owner_role(session):
        branch = create_branch(session, project, "Unmerged staff")
        with selected_branch_scope(branch.id):
            entity = _entity(session, project, name)
            entity.project_branch_id = branch.id
            session.add(entity)
            session.flush()
            return entity.id


def _claims(session: Session, project: Project, entities: list[Entity], email: str) -> None:
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id, name=f"email_{uuid.uuid4().hex[:8]}", display_name="Email"
    )
    session.add(namespace)
    session.flush()
    for entity in entities:
        session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name=entity.entity_type,
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=email,
                normalized_value=email,
                validation_status="valid",
            )
        )
    session.flush()


def _links_url(project: Project, user_id: Any) -> str:
    return f"/api/admin/access/projects/{project.id}/people/user/{user_id}/links"


def _person(admin: TestClient, project: Project, user_id: Any) -> dict[str, Any]:
    response = admin.get(f"/api/admin/access/projects/{project.id}/people/user/{user_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _search(session: Session, project: Project, query: str, link_target: bool) -> list[dict]:
    item = WorkItem(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        kind="check_access",
        asset_kind=None,
        target_id=None,
        principal_kind=None,
        rule_id=None,
        payload={
            "principal_kind": "user",
            "principal_id": str(uuid.uuid4()),
            "asset_kind": "entity",
            "record_id": None,
            "query": query,
            "offset": 0,
            "link_target": link_target,
        },
        processed=0,
        total=None,
        cursor=None,
        attempts=0,
        requested_by=None,
    )
    result = check_access(session, item)
    assert result["decision"] == "choose"
    return result["matches"]


def test_link_search_offers_only_live_main_records(db_session: Session, project: Project):
    live = _entity(db_session, project, "Marjory Brown")
    archived = _entity(db_session, project, "Marjory Pellor")
    _archive(db_session, archived)
    branch_only = _branch_only(db_session, project, "Marjory Branch")
    db_session.commit()

    linkable = _search(db_session, project, "Marjory", link_target=True)
    unfiltered = _search(db_session, project, "Marjory", link_target=False)

    assert linkable == [{"id": str(live.id), "name": "Marjory Brown", "type": "staff_member"}]
    # The access check's own search is unchanged: it still names every record.
    assert {m["id"] for m in unfiltered} == {str(live.id), str(archived.id), str(branch_only)}


def test_link_search_flag_is_refused_outside_a_record_name_search(
    admin: TestClient, project: Project
):
    response = admin.post(
        f"/api/admin/access/projects/{project.id}/check",
        json={
            "principal_kind": "user",
            "principal_id": str(uuid.uuid4()),
            "asset_kind": "entity",
            "record_id": str(uuid.uuid4()),
            "link_target": True,
        },
    )
    assert response.status_code == 422, response.text


def test_new_links_to_archived_or_branch_records_are_refused(
    admin: TestClient, admin_user, project: Project, db_session: Session
):
    archived = _entity(db_session, project, "Marjory Pellor")
    _archive(db_session, archived)
    merged = _entity(db_session, project, "Marjory Brewer")
    _archive(db_session, merged, ARCHIVE_REASON_MERGE)
    branch_only = _branch_only(db_session, project, "Marjory Branch")
    db_session.commit()

    refusals = {
        archived.id: "Marjory Pellor is archived. Link its current record instead.",
        merged.id: (
            "Marjory Brewer was merged into another record. Link the record it was merged into."
        ),
        branch_only: "Marjory Branch exists only on a branch. Link a record on Main.",
    }
    for entity_id, message in refusals.items():
        response = admin.put(
            _links_url(project, admin_user.id), json={"entity_ids": [str(entity_id)]}
        )
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == message
    assert _person(admin, project, admin_user.id)["links"] == []


def test_a_kept_stale_link_does_not_block_other_link_edits(
    admin: TestClient, admin_user, project: Project, db_session: Session
):
    stale = _entity(db_session, project, "Marjory Pellor")
    other = _entity(db_session, project, "Alma Brenwick")
    db_session.commit()
    stale_id, other_id = stale.id, other.id
    linked = admin.put(_links_url(project, admin_user.id), json={"entity_ids": [str(stale_id)]})
    assert linked.status_code == 200, linked.text
    _archive(db_session, stale)
    db_session.commit()

    kept = admin.put(
        _links_url(project, admin_user.id), json={"entity_ids": [str(stale_id), str(other_id)]}
    )

    assert kept.status_code == 200, kept.text
    links = {
        link["entity_id"]: link["state"] for link in _person(admin, project, admin_user.id)["links"]
    }
    assert links == {str(stale_id): "archived", str(other_id): "live"}


def test_a_superseded_link_names_the_live_record_with_its_identifier(
    admin: TestClient, admin_user, project: Project, db_session: Session
):
    stale = _entity(db_session, project, "Marjory Pellor")
    live = _entity(db_session, project, "Marjory Brown")
    other_type = _entity(db_session, project, "Marjory Person", entity_type="person")
    _claims(db_session, project, [stale, live, other_type], "mpellor@example.test")
    db_session.commit()
    stale_id, live_id = stale.id, live.id
    assert (
        admin.put(
            _links_url(project, admin_user.id), json={"entity_ids": [str(stale_id)]}
        ).status_code
        == 200
    )
    _archive(db_session, stale)
    db_session.commit()

    [link] = _person(admin, project, admin_user.id)["links"]

    assert link["state"] == "archived"
    assert link["replacement"] == {
        "entity_id": str(live_id),
        "name": "Marjory Brown",
        "type": "staff_member",
    }


def test_an_ambiguous_identifier_names_no_replacement(
    admin: TestClient, admin_user, project: Project, db_session: Session
):
    stale = _entity(db_session, project, "Marjory Pellor")
    first = _entity(db_session, project, "Marjory Brown")
    second = _entity(db_session, project, "Marjory Black")
    _claims(db_session, project, [stale, first, second], "shared@example.test")
    db_session.commit()
    stale_id = stale.id
    admin.put(_links_url(project, admin_user.id), json={"entity_ids": [str(stale_id)]})
    _archive(db_session, stale)
    db_session.commit()

    [link] = _person(admin, project, admin_user.id)["links"]

    assert link["state"] == "archived" and link["replacement"] is None


def test_a_merged_link_names_its_survivor(
    admin: TestClient, admin_user, project: Project, db_session: Session
):
    keeper = _entity(db_session, project, "Marjory Brewer", entity_type="person")
    loser = _entity(db_session, project, "B. Brewer", entity_type="person")
    db_session.commit()
    keeper_id, loser_id = keeper.id, loser.id
    assert (
        admin.put(
            _links_url(project, admin_user.id), json={"entity_ids": [str(loser_id)]}
        ).status_code
        == 200
    )
    with system_scope(db_session):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=[loser_id],
            actor_id=None,
            canonical_name=None,
            note="same person",
        )
    db_session.commit()

    [link] = _person(admin, project, admin_user.id)["links"]

    assert link["state"] == "merged"
    assert link["replacement"]["entity_id"] == str(keeper_id)
