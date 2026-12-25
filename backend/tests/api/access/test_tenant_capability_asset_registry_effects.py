# ruff: noqa: F811

"""Asset registry routes a tenant capability gates act on every document for a non-member.

Each test runs the route as a holder who is a member of no project and checks the
result matches the tenant administrator's, and that mutations changed the rows
themselves (the database, not only the response).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.assets.network_graph_projection import (
    NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
)
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.assets.types import AssetKind
from backend.tests.api.access.test_tenant_capability_read_routes import (  # noqa: F401
    DOCUMENTS,
    _api,
    holder,
    world,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _register_partitions(session: Session, documents: list[Any]) -> None:
    for document in documents:
        add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(document.id))
    session.commit()


# ---------------------------------------------------------------------------
# Asset registry: partitions, backfill, materialize, stale materializations
# ---------------------------------------------------------------------------


def test_partitions_list_every_document(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    _register_partitions(db_session, world["documents"])
    person = holder(db_session, world, "tenant.asset.manage")
    url = "/api/admin/assets/document.chunks/partitions"
    as_holder = _api(client, person, "GET", url)
    as_admin = _api(client, world["admin"], "GET", url)
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text
    assert as_holder.json() == as_admin.json()
    assert {str(d.id) for d in world["documents"]} <= set(as_holder.json()["keys"])


def test_asset_backfill_plans_and_runs_every_partition(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    _register_partitions(db_session, world["documents"])
    person = holder(db_session, world, "tenant.asset.manage")
    url = "/api/admin/assets/document.chunks/backfill"
    body = {"dry_run": True, "project_id": str(world["project"].id), "limit": 10}
    planned = _api(client, person, "POST", url, json=body)
    as_admin = _api(client, world["admin"], "POST", url, json=body)
    assert planned.status_code == as_admin.status_code == 200, planned.text
    assert planned.json()["planned"] == as_admin.json()["planned"]
    assert {item["partition_key"] for item in planned.json()["planned"]} == {
        str(d.id) for d in world["documents"]
    }
    ran = _api(client, person, "POST", url, json={**body, "dry_run": False})
    assert ran.status_code == 200, ran.text
    assert len(ran.json()["per_partition"]) == DOCUMENTS
    audited = db_session.execute(
        text(
            "SELECT count(*) FROM audit_log WHERE event_type = 'admin.asset.backfill' "
            "AND target_id = 'document.chunks'"
        )
    ).scalar_one()
    assert audited >= 3


def test_materialize_dispatches_for_a_registered_document(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    _register_partitions(db_session, world["documents"])
    person = holder(db_session, world, "tenant.asset.manage")
    url = "/api/admin/assets/document.chunks/materialize"
    body = {"partition_key": str(world["documents"][0].id)}
    as_holder = _api(client, person, "POST", url, json=body)
    as_admin = _api(client, world["admin"], "POST", url, json=body)
    assert as_holder.status_code == as_admin.status_code, as_holder.text
    assert as_holder.status_code == 200, as_holder.text
    strip = lambda b: {k: v for k, v in b.items() if k != "per_asset"}  # noqa: E731
    assert strip(as_holder.json()) == strip(as_admin.json())
    assert as_holder.json()["succeeded"] + as_holder.json()["failed"] >= 1
    assert as_holder.json()["per_asset"], "the compute ran for the document"


def test_stale_materializations_list_and_repair(
    client: TestClient, db_session: Session, world: dict[str, Any]
) -> None:
    project = world["project"]
    upstream, downstream = world["documents"][0], world["documents"][1]
    projection = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=world["a"].id,
        graph_signature="old-signature",
        layout_algorithm="force",
    )
    db_session.add(projection)
    db_session.flush()
    add_partition_key(db_session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))
    now = datetime.now(timezone.utc)
    db_session.add_all(
        [
            AssetEdge(
                tenant_id=world["a"].id,
                upstream_kind=AssetKind.DOCUMENT.value,
                upstream_id=upstream.id,
                downstream_kind=AssetKind.DOCUMENT.value,
                downstream_id=downstream.id,
                edge_type="derived_from",
            ),
            AssetEdge(
                tenant_id=world["a"].id,
                upstream_kind=AssetKind.DOCUMENT.value,
                upstream_id=upstream.id,
                downstream_kind=AssetKind.NETWORK_GRAPH_PROJECTION.value,
                downstream_id=projection.id,
                edge_type="authorship_changed",
            ),
            AssetMaterialization(
                tenant_id=world["a"].id,
                asset_kind=AssetKind.DOCUMENT.value,
                asset_id=downstream.id,
                emitted_at=now - timedelta(hours=2),
            ),
            AssetMaterialization(
                tenant_id=world["a"].id,
                asset_kind=AssetKind.NETWORK_GRAPH_PROJECTION.value,
                asset_id=projection.id,
                emitted_at=now - timedelta(hours=2),
            ),
            AssetMaterialization(
                tenant_id=world["a"].id,
                asset_kind=AssetKind.DOCUMENT.value,
                asset_id=upstream.id,
                emitted_at=now,
            ),
        ]
    )
    db_session.commit()
    person = holder(db_session, world, "tenant.asset.manage")
    url = "/api/admin/assets/stale-materializations"
    as_holder = _api(client, person, "GET", url)
    as_admin = _api(client, world["admin"], "GET", url)
    assert as_holder.status_code == as_admin.status_code == 200, as_holder.text
    assert as_holder.json() == as_admin.json()
    rows = {row["asset_id"]: row for row in as_holder.json()["rows"]}
    assert rows[str(downstream.id)]["asset_name"] == downstream.title
    assert rows[str(downstream.id)]["upstream_name"] == upstream.title
    assert rows[str(projection.id)]["repair_partition_key"] == str(project.id)
    before = db_session.execute(
        text("SELECT count(*) FROM asset_materializations WHERE asset_id = :id"),
        {"id": projection.id},
    ).scalar_one()
    repair = f"{url}/repair?asset_kind=network_graph_projection&asset_id={projection.id}"
    repair_body = {"partition_key": rows[str(projection.id)]["repair_partition_key"]}
    repaired = _api(client, person, "POST", repair, json=repair_body)
    as_admin_repair = _api(client, world["admin"], "POST", repair, json=repair_body)
    assert (repaired.status_code, as_admin_repair.status_code) == (200, 200), (
        repaired.text,
        as_admin_repair.text,
    )
    assert repaired.json()["partition_key"] == as_admin_repair.json()["partition_key"]
    assert (repaired.json()["succeeded"], repaired.json()["failed"]) == (
        as_admin_repair.json()["succeeded"],
        as_admin_repair.json()["failed"],
    )
    after = db_session.execute(
        text("SELECT count(*) FROM asset_materializations WHERE asset_id = :id"),
        {"id": projection.id},
    ).scalar_one()
    assert after > before
