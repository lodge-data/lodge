"""Library listings must handle files larger than a 32-bit integer."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.tests.api.apps.test_library_api import _authenticate, _document

pytestmark = pytest.mark.integration


def test_library_lists_large_files_with_other_asset_kinds(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _authenticate(client, admin_user)
    _document(db_session, project, "Notes")
    sizes = {"Small video": 1_000, "Large video": 5_000_000_000}
    for name, size in sizes.items():
        db_session.add(
            FileAsset(
                project_id=project.id,
                tenant_id=project.tenant_id,
                name=name,
                filename=f"{name}.mp4",
                content_type="video/mp4",
                blob_key=f"test/{name}",
                size_bytes=size,
            )
        )
    db_session.commit()
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db_session.execute(text("SET CONSTRAINTS ALL DEFERRED"))

    for sort in ("name", "size"):
        response = client.get(
            f"/api/projects/{project.id}/library/folders/root/children", params={"sort": sort}
        )
        assert response.status_code == 200, response.text
        items = {item["name"]: item for item in response.json()["items"]}
        assert set(items) == {"Notes", *sizes}
        for name, size in sizes.items():
            assert items[name]["asset"]["size_metric"] == size
