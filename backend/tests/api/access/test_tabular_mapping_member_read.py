"""A project member who lacks tenant.ontology.manage can still READ mapping
status on their own table -- the root fix for the member-facing "This action
requires the tenant.ontology.manage capability" banner and the false "No
active mapping" it produced on a table page for a member whose table WAS
mapped. The write/materialize surface stays admin-only.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.permissions.role_definitions import create_role

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _active_mapping(session: Session, project: Project) -> TabularOntologyMapping:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "name", "type": "TEXT"}],
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Roster people",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "person"},
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _member(session: Session, project: Project, admin: User, *, schema_read: bool = True) -> User:
    """A project member holding only read-grade capabilities -- no
    tenant.ontology.manage, no ontology write authority. Modeled on the
    analyst/reviewer/decision-authority roles this fix targets."""
    role = create_role(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="member-read-fixture",
        name="Member",
        # A custom analyst role: ontology.schema.read, and NOT
        # ontology.build.read. A fixture holding build.read would hide the 404.
        capabilities=[
            "project.read",
            "asset.read.metadata",
            "asset.read.content",
            *(["ontology.schema.read"] if schema_read else []),
            "ontology.data.read",
        ],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    session.flush()
    user = User(
        tenant_id=project.tenant_id,
        email=f"member-{uuid.uuid4().hex[:8]}@mapping-read.test",
        display_name="Member",
        hashed_password="x",
        is_active=True,
    )
    session.add(user)
    session.flush()
    session.add(
        ProjectMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=user.id,
            role_id=role.id,
            added_by=admin.id,
        )
    )
    session.commit()
    return user


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


def test_member_without_tenant_capability_can_list_and_read_the_mapping(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    mapping = _active_mapping(db_session, project)
    member = _member(db_session, project, admin_user)

    listed = client.get(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        headers=_auth(member),
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [str(mapping.id)]
    assert listed.json()[0]["status"] == "active"

    single = client.get(
        f"/api/ontology/tabular/mappings/{mapping.id}",
        headers=_auth(member),
    )
    assert single.status_code == 200, single.text
    assert single.json()["status"] == "active"


def test_member_without_tenant_capability_still_cannot_mutate_the_mapping(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    mapping = _active_mapping(db_session, project)
    member = _member(db_session, project, admin_user)

    materialize = client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize",
        json={},
        headers=_auth(member),
    )
    assert materialize.status_code == 403, materialize.text

    created = client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json={"datatable_id": str(mapping.datatable_id), "mapping_config": {}},
        headers=_auth(member),
    )
    assert created.status_code == 403, created.text


def test_project_member_without_schema_capability_cannot_read_mapping(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    mapping = _active_mapping(db_session, project)
    member = _member(db_session, project, admin_user, schema_read=False)
    headers = _auth(member)
    assert (
        client.get(f"/api/ontology/tabular/mappings/{mapping.id}", headers=headers).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/projects/{project.id}/ontology/tabular/mappings", headers=headers
        ).status_code
        == 404
    )
