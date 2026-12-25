"""The map's placement reads touch each table once, whatever the estimates.

Right after a bulk load the planner has no statistics for the new rows. It
estimates one row on each side of the placement-to-entity join and can choose a
nested loop that rescans every project placement for each entity.

These tests capture every statement the region read and the placement report
issue, then run each one under EXPLAIN ANALYZE with hash and merge joins turned
off, which is what a one-row estimate amounts to: nested loops everywhere. No
scan of ``entities`` or ``entity_geo_positions`` may then run more than once,
so no estimate can turn either read into rows times rows.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.api.network.geo import _placement_report
from backend.core.ontology.branch_scope import branch_scope_sql_params
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.containment import (
    region_candidates,
)
from backend.tests.support.geo_seed_helpers import bind_facility_type, place_facility

pytestmark = pytest.mark.unit

_FACILITIES = 120
_SQUARE = "POLYGON ((-86.6 34.7, -86.5 34.7, -86.5 34.8, -86.6 34.8, -86.6 34.7))"
_WATCHED = {"entities", "entity_geo_positions"}


@pytest.fixture
def placed_project(db_session: Session, project: Project) -> Project:
    bind_facility_type(db_session, project)
    for index in range(_FACILITIES):
        place_facility(
            db_session,
            project,
            f"Plant {index}",
            lon=-86.58 + index * 1e-4,
            lat=34.73,
            geometry_wkt=_SQUARE,
        )
    return project


def _params(project: Project, *, candidate_limit: int) -> dict[str, Any]:
    return {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "min_mention_count": 0,
        "min_lon": -180.0,
        "min_lat": -85.0,
        "max_lon": 180.0,
        "max_lat": 85.0,
        "candidate_limit": candidate_limit,
        **branch_scope_sql_params(),
    }


@contextmanager
def _captured(session: Session) -> Iterator[list[tuple[str, Any]]]:
    statements: list[tuple[str, Any]] = []
    connection = session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _executemany) -> None:
        statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(connection, "before_cursor_execute", record)


def _repeated_scans(session: Session, statements: list[tuple[str, Any]]) -> list[str]:
    """Each watched scan that ran more than once, across ``statements``."""

    connection = session.connection()
    connection.exec_driver_sql("SET LOCAL enable_hashjoin = off")
    connection.exec_driver_sql("SET LOCAL enable_mergejoin = off")
    repeated: list[str] = []

    def walk(node: dict[str, Any]) -> None:
        relation = node.get("Relation Name")
        if relation in _WATCHED and int(node["Actual Loops"]) > 1:
            repeated.append(f"{node['Node Type']} on {relation} x{node['Actual Loops']}")
        for child in node.get("Plans", ()):
            walk(child)

    for statement, parameters in statements:
        if not statement.lstrip().upper().startswith(("SELECT", "WITH")):
            continue
        plan = connection.exec_driver_sql(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement}", parameters
        ).scalar_one()
        walk((json.loads(plan) if isinstance(plan, str) else plan)[0]["Plan"])
    return repeated


def test_region_read_scans_each_table_once(db_session: Session, placed_project: Project) -> None:
    params = _params(placed_project, candidate_limit=_FACILITIES + 1)

    with _captured(db_session) as statements:
        rows = region_candidates(db_session, params, entity_type_filter=False, geometry_only=True)

    assert len(rows) == _FACILITIES
    assert [row["entity_id"] for row in rows] == sorted(row["entity_id"] for row in rows)
    assert _repeated_scans(db_session, statements) == []


def test_region_read_pages_without_skipping(db_session: Session, placed_project: Project) -> None:
    whole = region_candidates(
        db_session,
        _params(placed_project, candidate_limit=_FACILITIES + 1),
        entity_type_filter=False,
    )
    pages: list[Any] = []
    after = None
    while True:
        page = region_candidates(
            db_session,
            {**_params(placed_project, candidate_limit=25), "after_entity_id": after},
            entity_type_filter=False,
        )
        pages.extend(row["entity_id"] for row in page)
        if len(page) < 25:
            break
        after = page[-1]["entity_id"]

    assert pages == [row["entity_id"] for row in whole]


def test_placement_report_scans_each_table_once(
    db_session: Session, placed_project: Project
) -> None:
    with _captured(db_session) as statements:
        report = _placement_report(db_session, project=placed_project)

    assert report["by_type"]["facility"]["placed"] == _FACILITIES
    assert report["by_type"]["facility"]["entities"] == _FACILITIES
    assert _repeated_scans(db_session, statements) == []
