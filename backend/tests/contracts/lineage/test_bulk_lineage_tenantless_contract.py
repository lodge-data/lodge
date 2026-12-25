from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.bulk import insert_asset_edges_bulk, record_asset_edges_bulk
from backend.modules.lineage.service.materializations import record_materialization

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "writer",
    [record_asset_edges_bulk, insert_asset_edges_bulk],
)
def test_bulk_lineage_allows_same_project_tenantless_endpoints(
    db_session: Session,
    admin_user,
    writer: Any,
) -> None:
    project = Project(
        id=uuid.uuid4(),
        name="Legacy tenantless lineage",
        tenant_id=None,
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.commit()
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project.id,
        display_name="Legacy rows",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        source_filename="rows.csv",
    )
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project.id,
        entity_type="person",
        canonical_name="Legacy Person",
    )
    db_session.add(table)
    db_session.add(entity)
    db_session.commit()

    values: Sequence[Mapping[str, Any]] = [
        {
            "tenant_id": None,
            "upstream_kind": AssetKind.DATATABLE.value,
            "upstream_id": table.id,
            "downstream_kind": AssetKind.ENTITY.value,
            "downstream_id": entity.id,
            "edge_type": "produces",
            "emitter_kind": "system",
        }
    ]
    assert writer(db_session, values=values) == 1  # type: ignore[call-arg]
    db_session.flush()

    edge = db_session.exec(
        select(AssetEdge).where(col(AssetEdge.downstream_id) == entity.id)
    ).one()
    assert edge.tenant_id is None


@pytest.mark.parametrize(
    "writer",
    [record_asset_edges_bulk, insert_asset_edges_bulk],
)
def test_bulk_lineage_rejects_cross_project_tenantless_endpoints(
    db_session: Session,
    admin_user,
    writer: Any,
) -> None:
    upstream_project = Project(
        id=uuid.uuid4(),
        name="Tenantless upstream",
        tenant_id=None,
        owner_id=admin_user.id,
    )
    downstream_project = Project(
        id=uuid.uuid4(),
        name="Tenantless downstream",
        tenant_id=None,
        owner_id=admin_user.id,
    )
    db_session.add(upstream_project)
    db_session.add(downstream_project)
    db_session.commit()
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=upstream_project.id,
        display_name="Upstream rows",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        source_filename="rows.csv",
    )
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=downstream_project.id,
        entity_type="person",
        canonical_name="Wrong Project",
    )
    db_session.add(table)
    db_session.add(entity)
    db_session.commit()

    with pytest.raises(ValueError, match="different projects"):
        writer(
            db_session,
            values=[
                {
                    "tenant_id": None,
                    "upstream_kind": AssetKind.DATATABLE.value,
                    "upstream_id": table.id,
                    "downstream_kind": AssetKind.ENTITY.value,
                    "downstream_id": entity.id,
                    "edge_type": "produces",
                    "emitter_kind": "system",
                }
            ],
        )


def test_materialization_allows_existing_tenantless_project_asset(
    db_session: Session,
    admin_user,
) -> None:
    project = Project(
        id=uuid.uuid4(),
        name="Legacy tenantless materialization",
        tenant_id=None,
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.commit()
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project.id,
        display_name="Legacy materialized rows",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        source_filename="rows.csv",
    )
    db_session.add(table)
    db_session.commit()

    event = record_materialization(
        db_session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=table.id,
        project_id=project.id,
        metadata={"source": "contract_test"},
    )

    assert event.tenant_id is None
    assert event.metadata_json["provenance_envelope"]["project_id"] == str(project.id)
    assert "tenant_id" not in event.metadata_json["provenance_envelope"]
