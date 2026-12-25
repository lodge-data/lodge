from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.files.common import file_or_404, project_tenant_id_or_404
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.tests.support.tenants import add_tenant

pytestmark = pytest.mark.contract


OWNER_ID = uuid.UUID("10000000-0000-4000-8000-000000000001")
PROJECT_TENANT_ID = uuid.UUID("20000000-0000-4000-8000-000000000001")
OTHER_TENANT_ID = uuid.UUID("30000000-0000-4000-8000-000000000001")


@pytest.fixture(autouse=True)
def organizations(db_session: Session) -> None:
    """Both organizations exist, as every person's organization does."""
    add_tenant(db_session, tenant_id=PROJECT_TENANT_ID)
    add_tenant(db_session, tenant_id=OTHER_TENANT_ID)


def _project(session: Session, *, tenant_id: uuid.UUID | None = PROJECT_TENANT_ID) -> Project:
    owner = User(
        id=OWNER_ID,
        email="tenant-proof@example.com",
        display_name="Tenant Proof",
        tenant_id=tenant_id,
    )
    project = Project(
        name="Tenant proof project",
        owner_id=OWNER_ID,
        tenant_id=tenant_id,
    )
    session.add(owner)
    session.add(project)
    session.flush()
    return project


def _file(session: Session, project: Project, *, tenant_id: uuid.UUID | None) -> FileAsset:
    file_asset = FileAsset(
        name="source.csv",
        filename="source.csv",
        project_id=project.id,
        tenant_id=tenant_id,
        blob_key="uploads/source.csv",
    )
    session.add(file_asset)
    session.flush()
    return file_asset


def test_file_lookup_rejects_child_tenant_drift(db_session: Session) -> None:
    project = _project(db_session)
    file_asset = _file(db_session, project, tenant_id=OTHER_TENANT_ID)

    with pytest.raises(HTTPException) as exc:
        file_or_404(db_session, project.id, file_asset.id)

    assert exc.value.status_code == 404
    assert exc.value.detail == "File not found"


def test_file_lookup_accepts_project_tenant_match(db_session: Session) -> None:
    project = _project(db_session)
    file_asset = _file(db_session, project, tenant_id=PROJECT_TENANT_ID)

    assert file_or_404(db_session, project.id, file_asset.id).id == file_asset.id
    assert project_tenant_id_or_404(db_session, project.id) == PROJECT_TENANT_ID


def test_file_lookup_accepts_matching_tenantless_file_but_rejects_tenant_required_write(
    db_session: Session,
) -> None:
    project = _project(db_session, tenant_id=None)
    file_asset = _file(db_session, project, tenant_id=None)

    assert file_or_404(db_session, project.id, file_asset.id).id == file_asset.id

    with pytest.raises(HTTPException) as project_exc:
        project_tenant_id_or_404(db_session, project.id)

    assert project_exc.value.status_code == 404


def test_file_lookup_rejects_tenanted_file_in_tenantless_project(db_session: Session) -> None:
    project = _project(db_session, tenant_id=None)
    file_asset = _file(db_session, project, tenant_id=OTHER_TENANT_ID)

    with pytest.raises(HTTPException) as exc:
        file_or_404(db_session, project.id, file_asset.id)

    assert exc.value.status_code == 404


def test_file_lookup_rejects_tenantless_file_in_tenanted_project(db_session: Session) -> None:
    project = _project(db_session)
    file_asset = _file(db_session, project, tenant_id=None)

    with pytest.raises(HTTPException) as exc:
        file_or_404(db_session, project.id, file_asset.id)

    assert exc.value.status_code == 404
