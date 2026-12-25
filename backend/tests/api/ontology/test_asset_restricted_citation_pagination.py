from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.permissions import add_member
from backend.tests.api.apps.asset_lineage_helpers import seed_document, seed_project
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_restricted_neighbor_is_filtered_before_citation_pagination(
    user_client: TestClient,
    admin_user: User,
    normal_user: User,
    db_session: Session,
) -> None:
    project = seed_project(db_session, admin_user, "restricted-pagination")
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    origin = seed_document(db_session, project, "citation-origin.txt")
    visible = seed_document(db_session, project, "visible-citation.txt")
    restricted = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Restricted citation source",
        source_files={},
        source_directories=[],
        dependencies={},
        created_by=admin_user.id,
    )
    db_session.add(restricted)
    db_session.flush()
    restricted_id = restricted.id
    for upstream_kind, upstream_id in (
        (AssetKind.DOCUMENT, visible.id),
        (AssetKind.APP_WORKSPACE, restricted_id),
    ):
        record_edge(
            db_session,
            upstream_kind=upstream_kind,
            upstream_id=upstream_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="quotes_from",
        )
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "app_workspaces", restricted_id, "staff")
    db_session.commit()

    response = user_client.get(
        f"/api/assets/document/{origin.id}/citations",
        params={"limit": 1},
    )
    assert response.status_code == 200, response.text
    assert response.json()["citations"][0]["other_id"] == str(visible.id)
    assert response.json()["has_more"] is False

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    entitled = user_client.get(f"/api/assets/document/{origin.id}/citations")
    assert entitled.status_code == 200, entitled.text
    assert {row["other_id"] for row in entitled.json()["citations"]} == {
        str(visible.id),
        str(restricted_id),
    }
