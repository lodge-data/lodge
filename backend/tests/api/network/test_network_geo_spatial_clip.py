"""The spatial clip surface, from a drawn ring to a materialized DataTable.

Clipping is the one geographic surface that WRITES, and everything that makes
it different from the read surfaces is pinned here: the row set it produces is
exactly the intersecting rows and nothing else, the derived table stays
clippable, an over-cap clip leaves no asset behind, and the answer does not
change when duckdb-spatial cannot be loaded -- only where the geometry test
ran.

The degraded case is not hypothetical. ``INSTALL spatial`` reaches
``extensions.duckdb.org``; on a network-restricted host it never succeeds, and
the failure this module exists to prevent is that host quietly answering a
spatial question with an unfiltered table.
"""

from __future__ import annotations

import uuid
from typing import Any, Iterator

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.api.network.geo as geo_routes
from backend.core.tables.duckdb import connection as duckdb_connection
from backend.core.tables.duckdb.spatial import (
    GEOMETRY_COLUMN_TYPE,
    reset_spatial_availability_cache,
)
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# Three square-degree footprints far enough apart that a ring around one holds
# no part of the others, so "which rows came back" is unambiguous.
_SEATTLE = "POLYGON((-122.5 47.4,-122.1 47.4,-122.1 47.8,-122.5 47.8,-122.5 47.4))"
_DENVER = "POLYGON((-105.2 39.6,-104.8 39.6,-104.8 39.9,-105.2 39.9,-105.2 39.6))"
_ATLANTA = "POLYGON((-84.6 33.6,-84.2 33.6,-84.2 33.9,-84.6 33.9,-84.6 33.6))"

_ROWS = {"Seattle": _SEATTLE, "Denver": _DENVER, "Atlanta": _ATLANTA}


@pytest.fixture(autouse=True)
def _spatial_probe_is_per_test() -> Iterator[None]:
    """Forget the process-wide probe around every test in this module.

    ``spatial_available`` caches for the process lifetime by design, so a test
    that simulates an air-gapped host would otherwise poison every test that
    ran after it -- and, run in the other order, would read the cached True and
    silently test the pushed-down path twice.
    """

    reset_spatial_availability_cache()
    yield
    reset_spatial_availability_cache()


def _ring(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [min_lon, min_lat],
                [max_lon, min_lat],
                [max_lon, max_lat],
                [min_lon, max_lat],
                [min_lon, min_lat],
            ]
        ],
    }


def _geometry_table(session: Session, project: Project, name: str = "Service areas") -> DataTable:
    """A DataTable whose ``area`` column is declared GEOMETRY.

    Built the way a real one is: ingest the WKT, then declare the column, which
    is exactly what the clip route does to its own output.
    """

    table = create_table_from_dataframe(
        session,
        project.id,
        name,
        pd.DataFrame(
            {
                "site": list(_ROWS),
                "area": list(_ROWS.values()),
            }
        ),
        source_filename="service_areas.csv",
    )
    columns = [
        {**column, "type": GEOMETRY_COLUMN_TYPE} if column.get("name") == "area" else column
        for column in table.columns or []
    ]
    table.columns = columns
    table.schema_overrides = {"area": GEOMETRY_COLUMN_TYPE}
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _clip(
    client: TestClient,
    project: Project,
    table: DataTable,
    box: tuple[float, float, float, float],
    *,
    target: str = "Denver clip",
) -> Any:
    return client.post(
        "/api/network/geo/spatial-clip",
        json={
            "project_id": str(project.id),
            "datatable_id": str(table.id),
            "polygon": _ring(*box),
            "target_table_name": target,
        },
    )


def _tables(session: Session, project: Project) -> list[DataTable]:
    return list(
        session.scalars(select(DataTable).where(col(DataTable.project_id) == project.id)).all()
    )


def _rows_of(session: Session, table: DataTable) -> list[dict]:
    from backend.core.security.sql_safety import quote_ident
    from backend.core.tables.duckdb.session import query_multi_table_arrow

    arrow = query_multi_table_arrow(
        session,
        f"SELECT * FROM {quote_ident(table.pg_table_name)}",
        [table],
    )
    return arrow.to_pandas().to_dict("records")


_DENVER_BOX = (-105.5, 39.4, -104.5, 40.1)


def test_a_clip_lands_exactly_the_rows_that_intersect_the_region(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    source = _geometry_table(db_session, project)

    response = _clip(admin_client, project, source, _DENVER_BOX)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["row_count"] == 1
    assert body["spatial_extension_available"] is True
    assert body["spatial_pushdown"] is True
    assert body["truncated"] is False

    created = db_session.get(DataTable, uuid.UUID(body["table_id"]))
    assert created is not None
    assert created.display_name == "Denver clip"
    rows = _rows_of(db_session, created)
    assert [row["site"] for row in rows] == ["Denver"]
    assert rows[0]["area"] == _DENVER


def test_the_clip_output_is_itself_clippable(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A derived table whose geometry came back as TEXT is a spatial dead end."""

    source = _geometry_table(db_session, project)
    first = _clip(admin_client, project, source, _DENVER_BOX)
    assert first.status_code == 200, first.text
    created = db_session.get(DataTable, uuid.UUID(first.json()["table_id"]))
    assert created is not None
    assert {column["name"]: column["type"] for column in created.columns}["area"] == (
        GEOMETRY_COLUMN_TYPE
    )
    # No geometry bookkeeping column rode along into the derived table.
    assert all(not str(column["name"]).startswith("__lodge_geom") for column in created.columns)

    again = _clip(admin_client, project, created, _DENVER_BOX, target="Denver clip twice")
    assert again.status_code == 200, again.text
    assert again.json()["row_count"] == 1


def test_a_region_holding_nothing_creates_an_empty_table_not_a_full_one(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    source = _geometry_table(db_session, project)

    # Open ocean south-west of everything seeded.
    response = _clip(admin_client, project, source, (-140.0, 10.0, -130.0, 15.0), target="Empty")

    assert response.status_code == 200, response.text
    assert response.json()["row_count"] == 0


def test_an_over_cap_clip_creates_nothing_at_all(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """413 before materialization, so no partial asset is left to be mistaken."""

    source = _geometry_table(db_session, project)
    before = {table.id for table in _tables(db_session, project)}
    # A cap of one: the CONUS-wide ring matches three rows.
    monkeypatch.setattr(geo_routes, "MAX_SPATIAL_CLIP_ROWS", 1)

    response = _clip(admin_client, project, source, (-130.0, 20.0, -60.0, 55.0), target="Too big")

    assert response.status_code == 413, response.text
    assert "narrow the region" in response.json()["detail"]
    db_session.expire_all()
    assert {table.id for table in _tables(db_session, project)} == before


def test_a_table_without_a_geometry_column_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    plain = create_table_from_dataframe(
        db_session,
        project.id,
        "Roster",
        pd.DataFrame({"name": ["Ada"]}),
        source_filename="roster.csv",
    )
    db_session.commit()

    response = _clip(admin_client, project, plain, _DENVER_BOX)

    assert response.status_code == 422, response.text
    assert "GEOMETRY" in response.json()["detail"]


def test_a_viewer_cannot_clip(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """Editor is the bar, and denial says nothing about the project."""

    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    source = _geometry_table(db_session, project)
    before = {table.id for table in _tables(db_session, project)}

    response = _clip(user_client, project, source, _DENVER_BOX)

    assert response.status_code == 404, response.text
    db_session.expire_all()
    assert {table.id for table in _tables(db_session, project)} == before


def test_the_answer_is_the_same_when_duckdb_spatial_cannot_be_loaded(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The air-gapped host answers the same question, in Python.

    ``_load_extensions`` is what both the probe and the query connection run,
    so stubbing it to a no-op is precisely the shape of a host that cannot
    reach the extension repository: no ST_ function resolves anywhere.
    """

    monkeypatch.setattr(duckdb_connection, "_load_extensions", lambda con: None)
    monkeypatch.setattr("backend.core.tables.duckdb.session._load_extensions", lambda con: None)
    source = _geometry_table(db_session, project)

    response = _clip(admin_client, project, source, _DENVER_BOX, target="Denver degraded")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["spatial_extension_available"] is False
    assert body["spatial_pushdown"] is False
    # The degradation is in WHERE the test ran, never in the row set.
    assert body["row_count"] == 1
    created = db_session.get(DataTable, uuid.UUID(body["table_id"]))
    assert created is not None
    assert [row["site"] for row in _rows_of(db_session, created)] == ["Denver"]
