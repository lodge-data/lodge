"""Actual HTTP search never discloses other people's private assets."""

import pytest

from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.tags import AssetTag
from backend.models.communications.conversations import Conversation
from backend.models.publishing import PublishedDataset

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def search_author(project, admin_user, provisioned_tenant):
    """Provision organizations before pinning reference writes to their tenant."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


@pytest.mark.parametrize("index_enabled", [False, True])
def test_actual_http_private_admission_pages_totals_and_facets(
    admin_client, db_session, project, admin_user, normal_user, monkeypatch, index_enabled
):
    monkeypatch.setattr(settings, "opensearch_enabled", index_enabled)
    own_chat = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=admin_user.id,
        title="Matching own chat",
    )
    other_chat = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=normal_user.id,
        title="Matching hidden chat",
    )
    own_publication = PublishedDataset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        published_by=admin_user.id,
        visibility="personal",
        label="Matching own publication",
        source_type="network",
        source_name_at_publish="Network",
        description="Full text " * 1000,
    )
    hidden_publication = PublishedDataset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        published_by=normal_user.id,
        visibility="personal",
        label="Matching hidden publication",
        source_type="network",
        source_name_at_publish="Network",
    )
    shared_publication = PublishedDataset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        published_by=normal_user.id,
        visibility="org",
        label="Matching shared publication",
        source_type="network",
        source_name_at_publish="Network",
    )
    db_session.add_all(
        [own_chat, other_chat, own_publication, hidden_publication, shared_publication]
    )
    db_session.flush()
    for row, kind in ((other_chat, "conversation"), (hidden_publication, "published_dataset")):
        db_session.add(
            AssetTag(
                project_id=project.id,
                tenant_id=project.tenant_id,
                asset_kind=kind,
                asset_id=row.id,
                label="secret",
            )
        )
    db_session.commit()
    base = f"/api/search/assets?q=Matching&project_id={project.id}"
    pages = []
    for offset in range(4):
        response = admin_client.get(f"{base}&size=1&from={offset}")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 3
        assert body["facets"]["kind"] == [
            {"key": "published_dataset", "count": 2},
            {"key": "conversation", "count": 1},
        ]
        assert body["facets"]["tags"] == []
        pages.extend(body["hits"])
    assert {hit["id"] for hit in pages} == {
        str(own_chat.id),
        str(own_publication.id),
        str(shared_publication.id),
    }
    assert len(pages) == 3
    assert next(hit for hit in pages if hit["id"] == str(own_publication.id))["description"] == (
        own_publication.description
    )
    secret = admin_client.get(f"{base}&tag=secret")
    assert secret.status_code == 200
    assert secret.json()["total"] == 0
    assert secret.json()["hits"] == []
    assert all(not buckets for buckets in secret.json()["facets"].values())


@pytest.mark.parametrize("tenant_bound", [False, True])
def test_authenticated_admin_tenant_selection_controls_search(
    admin_client, db_session, admin_user, provisioned_tenant, tenant_bound
):
    from backend.models.projects.projects import Project
    from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

    assert admin_user.tenant_id is None
    home = Project(
        name="Home tenant project", tenant_id=DEFAULT_TEST_TENANT_ID, owner_id=admin_user.id
    )
    selected = Project(
        name="Selected tenant project", tenant_id=provisioned_tenant.id, owner_id=admin_user.id
    )
    row_ids = []
    for tenant_project in (home, selected):
        with tenant_scope(tenant_project.tenant_id):
            db_session.add(tenant_project)
            db_session.flush()
            row = PublishedDataset(
                project_id=tenant_project.id,
                tenant_id=tenant_project.tenant_id,
                published_by=admin_user.id,
                visibility="personal",
                label="Matching tenant asset",
                source_type="network",
                source_name_at_publish="Network",
            )
            db_session.add(row)
            db_session.flush()
            row_ids.append(str(row.id))
    db_session.commit()
    if tenant_bound:
        admin_user.tenant_id = DEFAULT_TEST_TENANT_ID
        db_session.add(admin_user)
        db_session.commit()
    url = "/api/search/assets?q=Matching"
    if tenant_bound:
        # An account of one organization cannot select one it does not belong to.
        refused = admin_client.get(url, headers={"X-Tenant-Id": str(provisioned_tenant.id)})
        assert refused.status_code == 403
        assert row_ids[1] not in refused.text
    chosen = DEFAULT_TEST_TENANT_ID if tenant_bound else provisioned_tenant.id
    response = admin_client.get(url, headers={"X-Tenant-Id": str(chosen)})
    assert response.status_code == 200
    assert response.json()["total"] == 1
    expected_id = row_ids[0] if tenant_bound else row_ids[1]
    assert response.json()["hits"][0]["id"] == expected_id
    ordinary = admin_client.get(url)
    assert ordinary.status_code == 200
    assert ordinary.json()["total"] == (1 if tenant_bound else 2)
