"""HTTP parameter and active-user boundary for the live search service."""

import uuid
from unittest.mock import patch

import pytest

from backend.modules.search.service import SearchHit, SearchResult

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def search_sql():
    result = SearchResult(
        total=1,
        hits=(
            SearchHit(
                id=str(uuid.uuid4()),
                kind="entity",
                name="Alice",
                description="",
                project_id=str(uuid.uuid4()),
                owner_id=None,
                tags=("finance",),
                quality_status="fail",
            ),
        ),
        facets={"kind": [("entity", 1)], "quality_status": [("fail", 1)]},
    )
    with patch("backend.modules.search.sql_search.query_sql", return_value=result) as search:
        yield search


def test_unauthenticated_401(client):
    assert client.get("/api/search/assets?q=anything").status_code == 401


def test_search_returns_hits_and_facets(admin_client, search_sql):
    response = admin_client.get("/api/search/assets?q=alice")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["hits"][0]["name"] == "Alice"
    assert body["hits"][0]["quality_status"] == "fail"
    assert body["hits"][0]["archived_at"] is None
    assert body["facets"]["kind"] == [{"key": "entity", "count": 1}]
    assert body["facets"]["quality_status"] == [{"key": "fail", "count": 1}]


def test_multi_value_filters_flow_to_live_query(admin_client, search_sql):
    response = admin_client.get(
        "/api/search/assets?q=x&kind=entity&kind=document&tag=finance&tag=quarterly"
        "&glossary_term=Revenue&quality_status=fail&include_archived=true"
    )
    assert response.status_code == 200
    filters = search_sql.call_args.kwargs["filters"]
    assert filters.kinds == ("entity", "document")
    assert filters.tags == ("finance", "quarterly")
    assert filters.glossary_terms == ("Revenue",)
    assert filters.quality_statuses == ("fail",)
    assert filters.include_archived is True


def test_default_excludes_archived(admin_client, search_sql):
    assert admin_client.get("/api/search/assets?q=x").status_code == 200
    assert search_sql.call_args.kwargs["filters"].include_archived is False


def test_no_memberships_short_circuits(user_client, search_sql):
    response = user_client.get("/api/search/assets?q=x")
    assert response.status_code == 200
    assert response.json()["total"] == 0
    search_sql.assert_not_called()


def test_malformed_project_id_dropped(admin_client, search_sql):
    valid = str(uuid.uuid4())
    response = admin_client.get(f"/api/search/assets?q=x&project_id=not-a-uuid&project_id={valid}")
    assert response.status_code == 200
    assert search_sql.call_args.kwargs["filters"].project_ids == (valid,)


def test_pagination_preserves_requested_offset(admin_client, search_sql):
    assert admin_client.get("/api/search/assets?q=x&size=50&from=50000").status_code == 200
    assert search_sql.call_args.kwargs["size"] == 50
    assert search_sql.call_args.kwargs["from_"] == 50000


@pytest.mark.parametrize("query", ["size=500", "kind=notakind"])
def test_invalid_query_rejected(admin_client, query):
    assert admin_client.get(f"/api/search/assets?q=x&{query}").status_code == 422


def test_demoted_admin_loses_bypass(admin_client, db_session, admin_user, search_sql):
    admin_user.is_admin = False
    db_session.add(admin_user)
    db_session.commit()
    response = admin_client.get("/api/search/assets?q=x")
    assert response.status_code == 200
    assert response.json()["total"] == 0
    search_sql.assert_not_called()


def test_current_tenant_reaches_live_query(
    admin_client, db_session, admin_user, provisioned_tenant, search_sql
):
    admin_user.tenant_id = provisioned_tenant.id
    db_session.add(admin_user)
    db_session.commit()
    assert admin_client.get("/api/search/assets?q=x").status_code == 200
    assert search_sql.call_args.kwargs["tenant_id"] == provisioned_tenant.id


def test_legacy_null_tenant_preserved(admin_client, admin_user, search_sql):
    assert admin_user.tenant_id is None
    assert admin_client.get("/api/search/assets?q=x").status_code == 200
    assert search_sql.call_args.kwargs["tenant_id"] is None


def test_deactivated_user_returns_401(admin_client, db_session, admin_user, search_sql):
    admin_user.is_active = False
    db_session.add(admin_user)
    db_session.commit()
    assert admin_client.get("/api/search/assets?q=x").status_code == 401
    search_sql.assert_not_called()


def test_global_admin_selected_tenant_reaches_live_query(
    admin_client, admin_user, provisioned_tenant, search_sql
):
    assert admin_user.tenant_id is None
    response = admin_client.get(
        "/api/search/assets?q=x", headers={"X-Tenant-Id": str(provisioned_tenant.id)}
    )
    assert response.status_code == 200
    assert search_sql.call_args.kwargs["tenant_id"] == provisioned_tenant.id
