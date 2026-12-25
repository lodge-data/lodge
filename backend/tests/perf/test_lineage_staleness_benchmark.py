"""Opt-in benchmark for the workspace-page lineage staleness read.

Seeds realistic lineage (connectors -> raw datatables -> transforms ->
derived datatables -> thousands of entities, with row-locator fan-in and
long materialization histories), plus noise tenants with the same shape,
then times :func:`compute_staleness` for one 50-entity page and prints the
query count and ``EXPLAIN (ANALYZE, BUFFERS)`` of every statement it runs.

Run::

    LODGE_RUN_STALENESS_BENCHMARK=1 pytest -s backend/tests/perf/test_lineage_staleness_benchmark.py
"""

from __future__ import annotations

import os
import statistics
import uuid
from time import perf_counter

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.modules.lineage import compute_staleness
from backend.modules.lineage.staleness import MAX_LINEAGE_DEPTH

pytestmark = pytest.mark.skipif(
    os.environ.get("LODGE_RUN_STALENESS_BENCHMARK") != "1",
    reason="set LODGE_RUN_STALENESS_BENCHMARK=1",
)

_ENTITIES = int(os.environ.get("LODGE_STALENESS_BENCHMARK_ENTITIES", "5000"))
_NOISE_TENANTS = int(os.environ.get("LODGE_STALENESS_BENCHMARK_NOISE_TENANTS", "5"))
_PAGE = 50
_RUNS = 40

# Shared producer shape per tenant: kind, count, materializations each.
_CONNECTORS, _CONNECTOR_MATS = 4, 2000
_RAW_TABLES, _RAW_MATS = 8, 1000
_TRANSFORMS, _TRANSFORM_MATS = 4, 500
_DERIVED_TABLES, _DERIVED_MATS = 6, 500
_ROW_EDGES_PER_ENTITY = int(os.environ.get("LODGE_STALENESS_BENCHMARK_ROW_EDGES", "3"))


def _seed_tenant(session: Session, tenant_id: uuid.UUID) -> list[tuple[str, uuid.UUID]]:
    """Seed one tenant's lineage in bulk SQL and return its entity refs.

    Depth is four hops (connector -> raw -> transform -> derived -> entity)
    with a raw -> entity shortcut edge per entity. Raw table 0 is older
    than its connector, so everything below it through the transforms is
    genuinely waiting on an upstream refresh.
    """
    ids = {
        "connector": [uuid.uuid4() for _ in range(_CONNECTORS)],
        "raw": [uuid.uuid4() for _ in range(_RAW_TABLES)],
        "transform": [uuid.uuid4() for _ in range(_TRANSFORMS)],
        "derived": [uuid.uuid4() for _ in range(_DERIVED_TABLES)],
    }
    entity_ids = [uuid.uuid4() for _ in range(_ENTITIES)]
    edges: list[tuple[str, uuid.UUID, str, uuid.UUID]] = []
    for i, raw in enumerate(ids["raw"]):
        edges.append(("connector", ids["connector"][i % _CONNECTORS], "datatable", raw))
    for i, transform in enumerate(ids["transform"]):
        edges.append(("datatable", ids["raw"][(2 * i) % _RAW_TABLES], "transform", transform))
        edges.append(("datatable", ids["raw"][(2 * i + 1) % _RAW_TABLES], "transform", transform))
    for i, derived in enumerate(ids["derived"]):
        edges.append(("transform", ids["transform"][i % _TRANSFORMS], "datatable", derived))
    session.execute(
        text(
            "INSERT INTO asset_edges (id, tenant_id, upstream_kind, upstream_id, "
            "downstream_kind, downstream_id, edge_type, emitter_kind, created_at, updated_at) "
            "SELECT gen_random_uuid(), :tenant, uk, ui, dk, di, 'produces', 'system', now(), now() "
            "FROM unnest(CAST(:uk AS text[]), CAST(:ui AS uuid[]), "
            "CAST(:dk AS text[]), CAST(:di AS uuid[])) AS e(uk, ui, dk, di)"
        ),
        {
            "tenant": tenant_id,
            "uk": [e[0] for e in edges],
            "ui": [e[1] for e in edges],
            "dk": [e[2] for e in edges],
            "di": [e[3] for e in edges],
        },
    )
    # Entity fan-in: row-locator edges from a derived table plus one
    # shortcut edge from a raw table.
    session.execute(
        text(
            "INSERT INTO asset_edges (id, tenant_id, upstream_kind, upstream_id, "
            "downstream_kind, downstream_id, edge_type, locator, emitter_kind, "
            "created_at, updated_at) "
            "SELECT gen_random_uuid(), :tenant, 'datatable', "
            "(CAST(:derived AS uuid[]))[1 + (e.n % :nd)], 'entity', e.id, 'produces', "
            "jsonb_build_object('row_ids', jsonb_build_array(e.n * 10 + r)), "
            "'system', now(), now() "
            "FROM unnest(CAST(:entities AS uuid[])) WITH ORDINALITY AS e(id, n) "
            "CROSS JOIN generate_series(1, :rows) AS r "
            "UNION ALL "
            "SELECT gen_random_uuid(), :tenant, 'datatable', "
            "(CAST(:raw AS uuid[]))[1 + (e.n % :nr)], 'entity', e.id, 'produces', "
            "NULL, 'system', now(), now() "
            "FROM unnest(CAST(:entities AS uuid[])) WITH ORDINALITY AS e(id, n)"
        ),
        {
            "tenant": tenant_id,
            "derived": ids["derived"],
            "nd": _DERIVED_TABLES,
            "raw": ids["raw"],
            "nr": _RAW_TABLES,
            "entities": entity_ids,
            "rows": _ROW_EDGES_PER_ENTITY,
        },
    )
    # Materialization histories. Newest per asset (days ago): connectors
    # 1.5, raw 1 except raw[0] at 2 (behind its connector), transforms 0.9,
    # derived 0.8, entities 0.5, so a page mixes fresh and upstream-pending
    # entities.
    producers = [
        ("connector", ids["connector"], _CONNECTOR_MATS, 1.5),
        ("datatable", ids["raw"][:1], _RAW_MATS, 2.0),
        ("datatable", ids["raw"][1:], _RAW_MATS, 1.0),
        ("transform", ids["transform"], _TRANSFORM_MATS, 0.9),
        ("datatable", ids["derived"], _DERIVED_MATS, 0.8),
        ("entity", entity_ids, 2, 0.5),
    ]
    for kind, asset_ids, count, newest_days in producers:
        session.execute(
            text(
                "INSERT INTO asset_materializations (id, tenant_id, asset_kind, asset_id, "
                "emitted_at, created_at, updated_at) "
                "SELECT gen_random_uuid(), :tenant, :kind, a.id, "
                "now() - make_interval(secs => (:newest * 86400) + (g * 3600)), now(), now() "
                "FROM unnest(CAST(:ids AS uuid[])) AS a(id) "
                "CROSS JOIN generate_series(0, :count - 1) AS g"
            ),
            {
                "tenant": tenant_id,
                "kind": kind,
                "ids": asset_ids,
                "count": count,
                "newest": newest_days,
            },
        )
    return [("entity", entity_id) for entity_id in entity_ids]


def test_workspace_page_staleness_benchmark(db_session: Session) -> None:
    tenant_id = uuid.uuid4()
    entity_refs = _seed_tenant(db_session, tenant_id)
    for _ in range(_NOISE_TENANTS):
        _seed_tenant(db_session, uuid.uuid4())
    analyze_table(db_session, "asset_edges")
    analyze_table(db_session, "asset_materializations")
    # A prime stride spreads the page across every derived and raw table.
    page = [entity_refs[(i * 97) % len(entity_refs)] for i in range(_PAGE)]

    for _ in range(3):
        compute_staleness(db_session, page, tenant_id=tenant_id)

    statements: list[tuple[str, object]] = []
    connection = db_session.connection()

    def _capture(_conn, _cursor, statement, parameters, _context, _executemany) -> None:
        statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", _capture)
    try:
        result = compute_staleness(db_session, page, tenant_id=tenant_id)
    finally:
        event.remove(connection, "before_cursor_execute", _capture)

    timings: list[float] = []
    for _ in range(_RUNS):
        started = perf_counter()
        compute_staleness(db_session, page, tenant_id=tenant_id)
        timings.append((perf_counter() - started) * 1000)

    counts: dict[str, int] = {}
    for status in result.values():
        counts[status.value] = counts.get(status.value, 0) + 1
    edge_rows = db_session.execute(text("SELECT count(*) FROM asset_edges")).scalar_one()
    mat_rows = db_session.execute(text("SELECT count(*) FROM asset_materializations")).scalar_one()
    print(
        f"\nseeded asset_edges={edge_rows} asset_materializations={mat_rows} "
        f"tenants={1 + _NOISE_TENANTS} entities/tenant={_ENTITIES} page={len(page)}"
    )
    print(f"statuses={counts}")
    print(f"queries per page={len(statements)}")
    print(
        f"compute_staleness ms: median={statistics.median(timings):.2f} "
        f"p95={sorted(timings)[int(0.95 * len(timings)) - 1]:.2f} "
        f"min={min(timings):.2f} runs={_RUNS}"
    )
    # Replay in order so the walk is explained under the same settings it
    # ran with; the set_config statements themselves are not interesting.
    for statement, parameters in statements:
        if "set_config" in statement:
            connection.exec_driver_sql(statement, parameters)
            continue
        plan = connection.exec_driver_sql(
            "EXPLAIN (ANALYZE, BUFFERS, SETTINGS) " + statement, parameters
        ).all()
        print("\n" + "\n".join(row[0] for row in plan))

    assert len(result) == len(page)
    assert len(statements) <= MAX_LINEAGE_DEPTH + 2
