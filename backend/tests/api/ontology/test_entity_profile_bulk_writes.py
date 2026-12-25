"""``POST /api/ontology/entities/profiles/batch``: one call, per-item gates.

A Claude.ai session needed 209 separate ``PATCH .../profile`` calls to add one
property to everyone. The bulk route runs the single edit's whole gate stack per
item, so these tests pin the contract that matters: allowed items persist, a
denied or invalid item reports its own status without touching its data or
blocking the others, a branch edit forks once and a repeat reuses the fork, and
nothing reaches an entity in another tenant.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import acting_as, join_organization
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

URL = "/api/ontology/entities/profiles/batch"


def _entity(session: Session, project: Project, name: str, **properties) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties={"given_name": name, **properties},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"bulk-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _api_key_headers(session: Session, owner: User, project: Project) -> dict[str, str]:
    from backend.modules.api_keys.service import issue_api_key

    issued = issue_api_key(
        session,
        name=f"bulk-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=[project.id],
        scopes=["read:entities", "write:entities"],
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}


def _items(entities: list[Entity], **fields) -> dict:
    return {"items": [{"entity_id": str(e.id), **fields} for e in entities]}


def _main_properties(session: Session, entity: Entity) -> dict:
    session.expire_all()
    row = session.get(Entity, entity.id)
    assert row is not None
    return dict(row.properties)


def test_bulk_adds_one_property_to_every_entity(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities = [_entity(db_session, project, f"Person {i}") for i in range(12)]

    response = admin_client.post(URL, json=_items(entities, properties={"cohort": "2026"}))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["succeeded"] == 12 and body["failed"] == 0
    assert [r["entity_id"] for r in body["results"]] == [str(e.id) for e in entities]
    for result in body["results"]:
        assert result["ok"] is True and result["status"] == 200
        assert result["profile"]["properties"]["cohort"] == "2026"
    for entity in entities:
        props = _main_properties(db_session, entity)
        assert props["cohort"] == "2026"
        assert props["given_name"] == entity.canonical_name
        read = admin_client.get(f"/api/ontology/entities/{entity.id}")
        assert read.json()["properties"]["cohort"] == "2026"


def test_bulk_edits_display_name_summary_and_aliases(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "Old Name")

    response = admin_client.post(
        URL,
        json={
            "items": [
                {
                    "entity_id": str(entity.id),
                    "display_name": "New Name",
                    "summary": "A summary",
                    "aliases": ["Nick"],
                }
            ]
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["results"][0]["ok"] is True
    db_session.expire_all()
    row = db_session.get(Entity, entity.id)
    assert row.canonical_name == "New Name"
    assert row.context_summary == "A summary"
    assert row.aliases == ["Nick"]


def test_mixed_batch_reports_each_denied_item_and_persists_the_rest(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    allowed_a = _entity(db_session, project, "Allowed A")
    allowed_b = _entity(db_session, project, "Allowed B")
    sealed = _entity(db_session, project, "Sealed")
    invalid = _entity(db_session, project, "Invalid")
    empty = _entity(db_session, project, "Empty")
    missing_id = uuid.uuid4()

    # A record-level requirement the admin holds no grant for: the sealed item
    # answers exactly as a missing one does.
    sealed_id = sealed.id
    sealing = define_dimension(db_session, project, "sealing", ["pii"])
    restrict_record(db_session, sealing, "entities", sealed_id, "pii")
    db_session.commit()

    response = admin_client.post(
        URL,
        json={
            "items": [
                {"entity_id": str(allowed_a.id), "properties": {"cohort": "x"}},
                {"entity_id": str(missing_id), "properties": {"cohort": "x"}},
                {"entity_id": str(sealed_id), "properties": {"cohort": "x"}},
                {"entity_id": str(invalid.id), "aliases": [""], "properties": {"cohort": "x"}},
                {"entity_id": str(empty.id)},
                {"entity_id": str(allowed_b.id), "properties": {"cohort": "x"}},
            ]
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    statuses = [(r["ok"], r["status"]) for r in body["results"]]
    assert statuses == [
        (True, 200),
        (False, 404),
        (False, 404),
        (False, 422),
        (False, 422),
        (True, 200),
    ]
    assert body["succeeded"] == 2 and body["failed"] == 4
    assert all(r["error"] for r in body["results"] if not r["ok"])
    assert all(r["profile"] is None for r in body["results"] if not r["ok"])
    assert _main_properties(db_session, allowed_a)["cohort"] == "x"
    assert _main_properties(db_session, allowed_b)["cohort"] == "x"
    for untouched in (invalid, empty):
        assert "cohort" not in _main_properties(db_session, untouched)
    admin = AccessPrincipal("user", str(admin_user.id))
    grant_principal(db_session, sealing, admin, "pii")
    db_session.commit()
    with acting_as(admin_user, project.tenant_id):
        assert "cohort" not in db_session.get(Entity, sealed_id).properties


def test_unexpected_item_error_is_reported_as_500_and_does_not_stop_the_batch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.api.ontology import entity_profile_bulk_writes as bulk

    first = _entity(db_session, project, "Boom")
    second = _entity(db_session, project, "Fine")
    real = bulk.apply_entity_profile_update

    def flaky(entity_id, update, user, *, with_hints):
        if entity_id == first.id:
            raise RuntimeError("secret internal detail")
        return real(entity_id, update, user, with_hints=with_hints)

    monkeypatch.setattr(bulk, "apply_entity_profile_update", flaky)

    response = admin_client.post(URL, json=_items([first, second], properties={"cohort": "y"}))

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert (results[0]["ok"], results[0]["status"]) == (False, 500)
    assert "secret internal detail" not in results[0]["error"]
    assert results[1]["ok"] is True
    assert "bulk profile edit failed" in caplog.text
    assert "cohort" not in _main_properties(db_session, first)
    assert _main_properties(db_session, second)["cohort"] == "y"


def test_branch_bulk_forks_once_and_second_call_reuses_forks(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities = [_entity(db_session, project, f"Branch {i}") for i in range(3)]
    branch = _branch(db_session, project)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}

    first = admin_client.post(
        URL, json=_items(entities, properties={"cohort": "a"}), headers=headers
    )
    assert first.status_code == 200, first.text
    assert first.json()["succeeded"] == 3

    second = admin_client.post(
        URL, json=_items(entities, properties={"tier": "b"}), headers=headers
    )
    assert second.status_code == 200, second.text
    assert second.json()["succeeded"] == 3

    db_session.expire_all()
    for entity in entities:
        changes = db_session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == "entity")
            .where(ProjectBranchChange.logical_resource_id == entity.id)
            .execution_options(include_all_project_branches=True)
        ).all()
        assert len(changes) == 1
        with selected_branch_scope(branch.id):
            working = visible_scoped_row_or_none(db_session, Entity, entity.id)
        assert working is not None and working.id != entity.id
        assert working.project_branch_id == branch.id
        assert working.properties["cohort"] == "a" and working.properties["tier"] == "b"
        main = db_session.get(Entity, entity.id)
        assert main.project_branch_id is None
        assert "cohort" not in main.properties and "tier" not in main.properties


def test_api_key_with_write_scope_can_bulk_update(
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    entities = [_entity(db_session, project, f"Key {i}") for i in range(2)]
    headers = _api_key_headers(db_session, admin_user, project)
    admin_client.headers.pop("Authorization", None)

    response = admin_client.post(
        URL, json=_items(entities, properties={"cohort": "k"}), headers=headers
    )

    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] == 2
    for entity in entities:
        assert _main_properties(db_session, entity)["cohort"] == "k"


def test_api_key_without_write_scope_is_refused(
    admin_client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    from backend.modules.api_keys.service import issue_api_key

    entity = _entity(db_session, project, "Read Only")
    issued = issue_api_key(
        db_session,
        name="ro",
        created_by=admin_user.id,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        project_ids=[project.id],
        scopes=["read:entities"],
    )
    db_session.commit()
    admin_client.headers.pop("Authorization", None)

    response = admin_client.post(
        URL,
        json=_items([entity], properties={"cohort": "no"}),
        headers={"Authorization": f"Bearer {issued.plaintext}"},
    )

    assert response.status_code in (401, 403), response.text
    assert "cohort" not in _main_properties(db_session, entity)


def test_over_the_per_call_max_is_rejected_whole(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "Cap")
    items = [{"entity_id": str(uuid.uuid4()), "properties": {"a": 1}} for _ in range(501)]

    response = admin_client.post(URL, json={"items": items})

    assert response.status_code == 422
    assert "cohort" not in _main_properties(db_session, entity)


def test_empty_items_and_malformed_body_are_422(admin_client: TestClient) -> None:
    assert admin_client.post(URL, json={"items": []}).status_code == 422
    assert admin_client.post(URL, json={"items": [{"properties": {"a": 1}}]}).status_code == 422
    assert admin_client.post(URL, json={}).status_code == 422


def test_duplicate_entity_id_rejects_the_whole_request(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "Dup")
    other = _entity(db_session, project, "Other")

    response = admin_client.post(
        URL,
        json={
            "items": [
                {"entity_id": str(other.id), "properties": {"cohort": "d"}},
                {"entity_id": str(entity.id), "properties": {"cohort": "d"}},
                {"entity_id": str(entity.id), "properties": {"cohort": "e"}},
            ]
        },
    )

    assert response.status_code == 422
    assert "duplicate entity_id" in response.text
    assert "cohort" not in _main_properties(db_session, entity)
    assert "cohort" not in _main_properties(db_session, other)


def test_entity_in_another_tenant_reports_404_for_that_item(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    provisioned_tenant,
    admin_user: User,
    normal_user: User,
) -> None:
    # A project editor in the default tenant: unlike the platform admin, the
    # per-item gates alone decide what they may reach.
    join_organization(db_session, normal_user, project.tenant_id)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    mine = _entity(db_session, project, "Mine")
    foreign_project = Project(
        id=uuid.uuid4(),
        tenant_id=provisioned_tenant.id,
        name="Foreign",
        description="other tenant",
        owner_id=project.owner_id,
    )
    db_session.add(foreign_project)
    db_session.commit()
    foreign = _entity(db_session, foreign_project, "Foreign Person")

    response = user_client.post(URL, json=_items([foreign, mine], properties={"cohort": "t"}))

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert (results[0]["ok"], results[0]["status"]) == (False, 404)
    assert results[0]["error"] in ("Entity not found", "Project not found")
    assert results[1]["ok"] is True
    assert "cohort" not in _main_properties(db_session, foreign)
    assert _main_properties(db_session, mine)["cohort"] == "t"


@pytest.mark.parametrize("explicit_tenant", [False, True])
def test_global_admin_bulk_keeps_each_project_scope_and_explicit_confinement(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    provisioned_tenant,
    explicit_tenant: bool,
) -> None:
    foreign_project = Project(
        tenant_id=provisioned_tenant.id,
        name="Second authorized project",
        owner_id=project.owner_id,
    )
    db_session.add(foreign_project)
    db_session.commit()
    first = _entity(db_session, project, "First local person")
    foreign = _entity(db_session, foreign_project, "Other project person")
    last = _entity(db_session, project, "Last local person")
    first_id, foreign_id, last_id = first.id, foreign.id, last.id
    headers = {"X-Tenant-Id": str(project.tenant_id)} if explicit_tenant else {}

    response = admin_client.post(
        URL,
        headers=headers,
        json=_items([first, foreign, last], properties={"cohort": "Scoped batch"}),
    )

    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [result["ok"] for result in results] == [True, not explicit_tenant, True]
    db_session.expire_all()
    stored = {}
    for identifier in (first_id, foreign_id, last_id):
        row = db_session.get(Entity, identifier)
        assert row is not None
        stored[identifier] = dict(row.properties)
    if explicit_tenant:
        assert results[1]["status"] == 404
        assert "cohort" not in stored[foreign_id]
    else:
        assert stored[foreign_id]["cohort"] == "Scoped batch"
    assert stored[first_id]["cohort"] == "Scoped batch"
    assert stored[last_id]["cohort"] == "Scoped batch"
