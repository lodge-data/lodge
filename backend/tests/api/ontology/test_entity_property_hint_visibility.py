"""Relationship hints name only records the caller may read, by name or ID."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.api.ontology.test_entity_temporal_properties import _create, _seed_types

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.mark.parametrize("reference", ["name", "id"])
def test_relationship_hints_honor_record_access(
    admin_client: TestClient,
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user,
    admin_user,
    reference: str,
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_lookup import role_id_for_key
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        restrict_record,
    )

    _seed_types(db_session, project)
    sealed = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Sealed Holdings",
    )
    db_session.add(sealed)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    sealed_id = sealed.id
    value = sealed.canonical_name if reference == "name" else str(sealed_id)
    sealing = define_dimension(db_session, project, "sealing", ["sealed"])
    restrict_record(db_session, sealing, "entities", sealed_id, "sealed")
    grant_principal(db_session, sealing, AccessPrincipal("user", str(admin_user.id)), "sealed")
    db_session.commit()
    response = _create(user_client, project, "Ada", {"employer": value})
    assert response.status_code == 201, response.text
    assert response.json()["hints"] == []
    from backend.tests.conftest import _token_for

    admin_client.headers.update({"Authorization": f"Bearer {_token_for(admin_user)}"})
    authorized = _create(admin_client, project, "Grace", {"employer": value})
    assert authorized.status_code == 201, authorized.text
    hints = authorized.json()["hints"]
    assert any(
        match["entity_id"] == str(sealed_id) for hint in hints for match in hint.get("matches", [])
    )


def test_relationship_hints_use_the_selected_branch(admin_client, db_session, project, admin_user):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.project_branches.service import create_project_branch

    _seed_types(db_session, project)
    branch = create_project_branch(
        db_session, project=project, name="Hint visibility", actor_id=admin_user.id
    )
    db_session.commit()
    with selected_branch_scope(branch.id):
        partner = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Branch partner",
        )
        db_session.add(partner)
        db_session.commit()
        partner_id = str(partner.id)
        assert partner.project_branch_id == branch.id
    hidden = _create(admin_client, project, "Main writer", {"employer": "Branch partner"})
    assert hidden.status_code == 201, hidden.text
    assert hidden.json()["hints"] == []
    admin_client.headers["X-Lodge-Branch-Id"] = str(branch.id)
    visible = _create(admin_client, project, "Branch writer", {"employer": "Branch partner"})
    assert visible.status_code == 201, visible.text
    assert any(
        match["entity_id"] == partner_id
        for hint in visible.json()["hints"]
        for match in hint.get("matches", [])
    )
