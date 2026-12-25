"""By-id reads and the branch header answer alike for what exists and what does not."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_entity_ref_reads import _delete_row
from backend.tests.support.merged_entities import make_entities

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_BY_ID_READS = (
    "/api/ontology/entities/{id}/timeline",
    "/api/ontology/entities/{id}/timeseries",
    "/api/ontology/entities/{id}/relationships",
    "/api/ontology/entities/{id}/lifecycle",
    "/api/ontology/entities/{id}/operations",
    "/api/ontology/entities/{id}/property-sources",
    "/api/ontology/entities/{id}/computed-values",
    "/api/ontology/entities/{id}",
)


def test_a_missing_branch_and_a_foreign_branch_get_the_same_body(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        description="",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    foreign = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="b",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(foreign)
    db_session.commit()

    def ask(branch_id: uuid.UUID):
        return admin_client.get(
            "/api/ontology/entities/page",
            params={"project_id": str(other.id)},
            headers={"X-Lodge-Branch-Id": str(branch_id)},
        )

    foreign_answer, missing_answer = ask(foreign.id), ask(uuid.uuid4())

    assert foreign_answer.status_code == missing_answer.status_code == 404
    assert foreign_answer.json() == missing_answer.json()


def _narrow_member(db_session: Session, project: Project, user: User) -> None:
    """A member whose role opens the project but holds no ontology capability."""

    from backend.core.authz.capabilities import KNOWN_CAPABILITIES
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_definitions import create_role

    user.tenant_id = project.tenant_id
    db_session.add(user)
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="metadata_only",
        name="Metadata only",
        capabilities=["project.read", "asset.read.metadata"],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    db_session.add(
        ProjectMember(
            project_id=project.id, tenant_id=project.tenant_id, user_id=user.id, role_id=role.id
        )
    )
    db_session.commit()


@pytest.mark.parametrize("route", _BY_ID_READS)
def test_a_member_without_ontology_read_cannot_tell_an_existing_entity_from_a_missing_one(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User, route: str
) -> None:
    (entity,) = make_entities(db_session, project, 1)
    _narrow_member(db_session, project, normal_user)
    entity_id = entity.id

    existing = user_client.get(route.format(id=entity_id))
    missing = user_client.get(route.format(id=uuid.uuid4()))

    assert existing.status_code == missing.status_code
    assert existing.json() == missing.json()


@pytest.mark.parametrize("route", _BY_ID_READS)
def test_a_caller_outside_the_project_cannot_tell_an_existing_entity_from_a_missing_one(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User, route: str
) -> None:
    (entity,) = make_entities(db_session, project, 1)
    # The caller is in the tenant but holds no role in the project.
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.commit()
    entity_id = entity.id

    existing = user_client.get(route.format(id=entity_id))
    missing = user_client.get(route.format(id=uuid.uuid4()))

    assert existing.status_code == missing.status_code
    assert existing.json() == missing.json()


def test_a_blocked_caller_gets_the_compliance_error_not_the_tombstone(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    (gone, successor) = make_entities(db_session, project, 2)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.commit()
    gone_id = gone.id
    _delete_row(db_session, gone_id, successor.id)
    project.export_controls = {"classification": "ITAR"}
    db_session.add(project)
    db_session.commit()

    for route in (
        "/api/ontology/entities/{id}",
        "/api/ontology/entities/{id}/timeseries",
        "/api/ontology/entities/{id}/timeline",
        "/api/ontology/entities/{id}/relationships",
    ):
        response = user_client.get(route.format(id=gone_id))
        assert response.status_code == 403, (route, response.text)
        assert "reason" not in response.text and "successor" not in response.text
