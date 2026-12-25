"""``GET /ontology/catalog`` lists the types of every project the caller can read."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.tests.support.asset_sharing_api import member
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_TENANT = {"X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}


def _project(db_session: Session, base: Project, name: str) -> Project:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=base.tenant_id,
        name=name,
        description="",
        owner_id=base.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    return other


def _types(db_session: Session, project: Project, *names: str) -> None:
    for name in names:
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                properties=[{"name": "label", "type": "string", "temporal": False}],
            )
        )
    db_session.commit()


def _entities(db_session: Session, project: Project, entity_type: str, count: int) -> list[Entity]:
    rows = make_entities(db_session, project, count)
    for row in rows:
        row.entity_type = entity_type
    db_session.commit()
    return rows


def _catalog(client: TestClient) -> dict[uuid.UUID, dict]:
    response = client.get("/api/ontology/catalog", headers=_TENANT)
    assert response.status_code == 200, response.text
    return {uuid.UUID(entry["project_id"]): entry for entry in response.json()["projects"]}


def _counts(entry: dict) -> dict[str, int | None]:
    return {row["name"]: row["entity_count"] for row in entry["entity_types"]}


def test_types_are_grouped_by_owning_project_with_properties_and_counts(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _project(db_session, project, "Other")
    _types(db_session, project, "organization")
    _types(db_session, other, "athlete", "team")
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=other.tenant_id,
            project_id=other.id,
            name="plays_for",
            display_name="Plays for",
            from_entity_type="athlete",
            to_entity_type="team",
            cardinality="many_to_one",
            properties=[{"name": "since", "type": "date", "temporal": False}],
        )
    )
    db_session.commit()
    _entities(db_session, project, "organization", 3)
    _entities(db_session, other, "athlete", 2)

    catalog = _catalog(admin_client)

    assert _counts(catalog[project.id]) == {"organization": 3}
    assert _counts(catalog[other.id]) == {"athlete": 2, "team": 0}
    athlete = next(r for r in catalog[other.id]["entity_types"] if r["name"] == "athlete")
    assert athlete["properties"] == [{"name": "label", "type": "string", "temporal": False}]
    (plays_for,) = catalog[other.id]["relationship_types"]
    assert (plays_for["name"], plays_for["from_entity_type"], plays_for["to_entity_type"]) == (
        "plays_for",
        "athlete",
        "team",
    )
    assert plays_for["properties"] == [{"name": "since", "type": "date", "temporal": False}]
    assert catalog[project.id]["relationship_types"] == []


@pytest.mark.parametrize("persisted", [True, False])
def test_merged_and_archived_entities_are_not_counted(
    admin_client: TestClient, db_session: Session, project: Project, persisted: bool
) -> None:
    _types(db_session, project, "organization")
    survivor, merged, archived, _live = _entities(db_session, project, "organization", 4)
    revision = merge_into(db_session, project, survivor, merged)
    archived.archived_at = merged.archived_at
    db_session.add(archived)
    db_session.commit()
    if persisted:
        persist_effective_memberships(db_session, revision=revision)
        db_session.commit()

    assert _counts(_catalog(admin_client)[project.id]) == {"organization": 2}


def test_a_member_sees_only_the_projects_they_can_read(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    hidden = _project(db_session, project, "Hidden")
    _types(db_session, project, "organization")
    _types(db_session, hidden, "secret_thing")
    member(db_session, project, normal_user)

    catalog = _catalog(user_client)

    assert set(catalog) == {project.id}
    assert "secret_thing" not in {
        row["name"] for entry in catalog.values() for row in entry["entity_types"]
    }


def test_two_readable_projects_are_both_listed_for_a_member(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    other = _project(db_session, project, "Second")
    _types(db_session, project, "organization")
    _types(db_session, other, "athlete")
    member(db_session, project, normal_user)
    member(db_session, other, normal_user)

    assert set(_catalog(user_client)) == {project.id, other.id}


def test_counts_come_through_row_security(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    _types(db_session, project, "organization")
    open_rows = _entities(db_session, project, "organization", 2)
    (restricted,) = _entities(db_session, project, "organization", 1)
    member(db_session, project, normal_user)
    defined = define_dimension(db_session, project, "division", ["alpha"])
    restrict_entity(db_session, defined, restricted.id, "alpha")
    db_session.commit()

    assert len(open_rows) == 2
    assert _counts(_catalog(user_client)[project.id]) == {"organization": 2}


def test_types_and_counts_are_each_read_once_however_many_projects_are_listed(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    for index in range(4):
        other = _project(db_session, project, f"Project {index}")
        _types(db_session, other, "athlete")
        _entities(db_session, other, "athlete", 1)
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    engine = db_session.get_bind().engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert len(_catalog(admin_client)) >= 5
    finally:
        event.remove(engine, "before_cursor_execute", record)

    def reads(table: str) -> int:
        return sum(
            1
            for sql in statements
            if f"FROM {table}" in sql and sql.lstrip().startswith(("SELECT", "WITH"))
        )

    assert reads("entity_type_definitions") == 1
    assert reads("relationship_type_definitions") == 1
    assert sum(1 for sql in statements if "JOIN entities entity_row" in sql) == 1
    # No project fell back to the per-project aggregate.
    assert not [sql for sql in statements if "FROM entities entity_row" in sql]


def test_a_branch_of_another_project_does_not_change_the_catalog(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    from backend.models.project_branches import ProjectBranch

    other = _project(db_session, project, "Branched")
    _types(db_session, other, "athlete")
    _entities(db_session, other, "athlete", 2)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"b-{uuid.uuid4().hex[:6]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    response = admin_client.get(
        "/api/ontology/catalog", headers={**_TENANT, "X-Lodge-Branch-Id": str(branch.id)}
    )

    assert response.status_code == 200, response.text
    listed = {e["project_id"]: _counts(e) for e in response.json()["projects"]}
    assert listed[str(other.id)] == {"athlete": 2}
