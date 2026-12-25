"""Guest record links follow canonical Main ownership after layered merges."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.database_roles import owner_role


@pytest.mark.parametrize("merged", [False, True])
def test_guest_link_accepts_main_member_and_refuses_unmerged_record(
    publisher: TestClient, db_session: Session, project: Project, merged: bool
) -> None:
    publisher.headers["X-Tenant-Id"] = str(project.tenant_id)
    guest = publisher.post(
        "/api/admin/guests",
        json={"email": "main-owner@example.test", "display_name": "Main owner"},
    )
    assert guest.status_code == 201, guest.text
    # The fixture represents a persisted layered merge; the HTTP admission
    # below still executes as the actual administrator through runtime RLS.
    with owner_role(db_session):
        branch = create_branch(db_session, project, "Guest record source")
        with selected_branch_scope(branch.id):
            entity = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type="person",
                canonical_name="Linked person",
                mention_count=1,
            )
            db_session.add(entity)
            db_session.flush()
            identity = entity.id
        if merged:
            join_main(db_session, project, branch)
        db_session.commit()
    response = publisher.post(
        f"/api/admin/guests/{guest.json()['id']}/links",
        json={"project_id": str(project.id), "entity_id": str(identity), "attest": True},
    )
    assert response.status_code == (201 if merged else 404), response.text
    if merged:
        assert any(link["entity_id"] == str(identity) for link in response.json()["links"])
