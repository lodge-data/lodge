"""An empty Library's root survives the independent request that first reads it."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.folders import AssetFolder
from backend.tests.conftest import _token_for
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize(
    "first_read", ["folders/root", "folders/root/children", "folders/root/counts", "tree"]
)
def test_first_read_returns_a_durable_root_for_the_next_write(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    engine: Engine,
    owner_engine: Engine,
    access_fixture: AccessFixture,
    first_read: str,
) -> None:
    f = access_fixture
    with Session(owner_engine) as owner:
        owner.execute(
            text(
                "INSERT INTO tenants(id,name,slug,display_name,status,settings_json) "
                "VALUES(:id,:slug,:slug,:slug,'active','{}'::jsonb) ON CONFLICT DO NOTHING"
            ),
            {"id": f.tenant, "slug": f"library-{f.tenant}"},
        )
        owner.commit()
        actor = owner.get(User, uuid.UUID(f.principal.principal_id))
        assert actor is not None
        headers = {"Authorization": "Bearer " + _token_for(actor), "X-Tenant-Id": str(f.tenant)}
    for route in ("browse", "structure"):
        monkeypatch.setattr(f"backend.api.library.{route}.get_session", lambda: Session(engine))
    base = f"/api/projects/{f.project}/library"
    first = client.get(f"{base}/{first_read}", headers=headers)
    assert first.status_code == 200, first.text
    # An independent connection must observe the committed root, even before
    # another request can recreate it with a different random ID.
    with Session(owner_engine) as owner:
        from sqlmodel import select

        root = owner.exec(select(AssetFolder).where(AssetFolder.project_id == f.project)).one()
        root_id = root.id
    response = client.post(
        f"{base}/folders", headers=headers, json={"name": "Originals", "parent_id": str(root_id)}
    )
    assert response.status_code == 201, response.text
    assert response.json()["parent_id"] == str(root_id)
    after = client.get(f"{base}/folders/root/children", headers=headers)
    assert after.status_code == 200, after.text
    assert after.json()["folder"]["id"] == str(root_id)
    assert [item["name"] for item in after.json()["items"]] == ["Originals"]
