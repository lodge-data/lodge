"""Document API and dependency export-control policy coverage."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import ProjectPolicyOperation, verify_project_export_controls
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.integration.access.policy_enforcement_test_helpers import (
    add_project_member,
    auth_user_for,
    client_for,
    flag_ear,
    flag_itar,
    seed_document,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def cleared_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email="cleared@test.local",
        display_name="cleared",
        is_admin=False,
        is_active=True,
        us_person_certified=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def uncleared_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email="uncleared@test.local",
        display_name="uncleared",
        is_admin=False,
        is_active=True,
        us_person_certified=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestDocumentsExportControlsRegression:
    def test_uncleared_member_blocked_on_chunks(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
        uncleared_user: User,
    ) -> None:
        doc = seed_document(db_session, project)
        add_project_member(db_session, project, uncleared_user)
        flag_ear(db_session, project)
        c = client_for(client, uncleared_user)
        res = c.get(f"/api/documents/{doc.id}/chunks")
        assert res.status_code == 403, res.text

    def test_cleared_member_allowed_on_chunks(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
        cleared_user: User,
    ) -> None:
        doc = seed_document(db_session, project)
        add_project_member(db_session, project, cleared_user)
        flag_ear(db_session, project)
        c = client_for(client, cleared_user)
        res = c.get(f"/api/documents/{doc.id}/chunks")
        assert res.status_code != 403, res.text

    def test_uncleared_member_blocked_on_get(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
        uncleared_user: User,
    ) -> None:
        doc = seed_document(db_session, project)
        add_project_member(db_session, project, uncleared_user)
        flag_itar(db_session, project)
        c = client_for(client, uncleared_user)
        res = c.get(f"/api/documents/{doc.id}")
        assert res.status_code == 403, res.text


class TestVerifyProjectExportControls:
    def test_uncleared_user_raises_403(
        self,
        db_session: Session,
        project: Project,
        uncleared_user: User,
    ) -> None:
        flag_itar(db_session, project)
        with pytest.raises(HTTPException) as ei:
            verify_project_export_controls(
                db_session,
                project.id,
                auth_user_for(uncleared_user),
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        assert ei.value.status_code == 403

    def test_cleared_user_passes(
        self,
        db_session: Session,
        project: Project,
        cleared_user: User,
    ) -> None:
        flag_itar(db_session, project)
        verify_project_export_controls(
            db_session,
            project.id,
            auth_user_for(cleared_user),
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

    def test_admin_user_bypasses(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        flag_itar(db_session, project)
        verify_project_export_controls(
            db_session,
            project.id,
            auth_user_for(admin_user, is_admin=True),
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
