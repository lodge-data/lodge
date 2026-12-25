"""Scale gates for App SDK hot ontology read paths.

Prevents query-plan regressions (such as materialized-CTE nested loops) that
pass at 25 rows but explode to multi-second / multi-GB buffer scans at 5,000+
operational records.
"""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.operations.runtime_counts import runtime_type_counts
from backend.modules.ontology.operations.runtime_view import build_operations_runtime

pytestmark = pytest.mark.integration

_TYPE_COUNT = 20
_ENTITIES_PER_TYPE = 250  # 5,000 operational records across 20 types
_RUN_COUNT = 200


def _total_shared_hits(plan_node: dict) -> int:
    hits = int(plan_node.get("Shared Hit Blocks", 0)) + int(plan_node.get("Shared Read Blocks", 0))
    for child in plan_node.get("Plans", ()):
        hits += _total_shared_hits(child)
    return hits


def _seed_operational_scale(session: Session, project: Project) -> list[EntityTypeDefinition]:
    entity_types = [
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"op_type_{idx:02d}",
            display_name=f"Op Type {idx:02d}",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "open",
                "states": [
                    {"name": "open", "display_name": "Open"},
                    {"name": "done", "display_name": "Done"},
                ],
            },
        )
        for idx in range(_TYPE_COUNT)
    ]
    session.add_all(entity_types)
    op_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="review_item",
        display_name="Review Item",
        target_entity_type="op_type_00",
        execution_adapter="noop",
    )
    session.add(op_type)
    session.flush()

    entity_rows: list[dict] = []
    first_type_ids: list[uuid.UUID] = []
    for type_idx in range(_TYPE_COUNT):
        type_name = f"op_type_{type_idx:02d}"
        for row_idx in range(_ENTITIES_PER_TYPE):
            entity_id = uuid.uuid4()
            if type_idx == 0:
                first_type_ids.append(entity_id)
            entity_rows.append(
                {
                    "id": entity_id,
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "entity_type": type_name,
                    "canonical_name": f"{type_name} #{row_idx}",
                    "properties": {"seq": row_idx, "bucket": type_name},
                }
            )
    session.bulk_insert_mappings(Entity, entity_rows)

    state_rows = [
        {
            "id": uuid.uuid4(),
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "entity_id": eid,
            "entity_type": "op_type_00",
            "state": "done" if idx % 3 == 0 else "open",
        }
        for idx, eid in enumerate(first_type_ids[:100])
    ]
    session.bulk_insert_mappings(OntologyObjectState, state_rows)

    run_rows = [
        {
            "id": uuid.uuid4(),
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "operation_type_id": op_type.id,
            "target_entity_id": first_type_ids[idx % len(first_type_ids)],
            "status": "pending_approval" if idx % 2 == 0 else "approved",
        }
        for idx in range(_RUN_COUNT)
    ]
    session.bulk_insert_mappings(OntologyOperationRun, run_rows)
    session.commit()
    return entity_types


def test_app_sdk_hot_reads_stay_bounded_at_5k_operational_records(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity_types = _seed_operational_scale(db_session, project)

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        # 1. Capture and EXPLAIN (ANALYZE, BUFFERS) the runtime_type_counts SQL.
        captured: list[tuple[str, dict]] = []

        def _capture(_conn, _cursor, statement, parameters, _context, _executemany) -> None:
            if "runtime_entities" in statement and "runtime_runs" in statement:
                captured.append((statement, parameters))

        event.listen(db_session.bind, "before_cursor_execute", _capture)
        try:
            counts = runtime_type_counts(
                db_session,
                project=project,
                entity_types=[t.name for t in entity_types],
            )
        finally:
            event.remove(db_session.bind, "before_cursor_execute", _capture)

        assert len(counts) == _TYPE_COUNT
        assert counts["op_type_00"] == {
            "loaded": _ENTITIES_PER_TYPE,
            "open": _RUN_COUNT,
            "pending": _RUN_COUNT // 2,
        }
        assert len(captured) == 1
        sql_stmt, sql_params = captured[0]
        raw_conn = db_session.connection().connection
        with raw_conn.cursor() as cur:
            cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql_stmt}", sql_params)
            plan_json = cur.fetchone()[0][0]
        buffer_blocks = _total_shared_hits(plan_json["Plan"])
        exec_ms = float(plan_json["Execution Time"])
        # The nested-loop regression hit >1,000,000 shared blocks and >800ms.
        assert buffer_blocks < 50_000, f"runtime_type_counts scanned {buffer_blocks} blocks"
        assert exec_ms < 500.0, f"runtime_type_counts took {exec_ms:.1f}ms"

        # 2. Lean operational runtime (opting out of counts/related/latest_run)
        # must issue strictly fewer SQL statements while preserving states.
        full_stmts: list[str] = []
        lean_stmts: list[str] = []

        def _count_full(_c, _cur, stmt, *_a) -> None:
            full_stmts.append(stmt)

        def _count_lean(_c, _cur, stmt, *_a) -> None:
            lean_stmts.append(stmt)

        event.listen(db_session.bind, "before_cursor_execute", _count_full)
        try:
            full_rt = build_operations_runtime(
                db_session,
                project=project,
                entity_types=entity_types,
                entity_type="op_type_00",
                limit=50,
                prioritize_pending=False,
            )
        finally:
            event.remove(db_session.bind, "before_cursor_execute", _count_full)

        event.listen(db_session.bind, "before_cursor_execute", _count_lean)
        try:
            started = time.perf_counter()
            lean_rt = build_operations_runtime(
                db_session,
                project=project,
                entity_types=entity_types,
                entity_type="op_type_00",
                limit=50,
                prioritize_pending=False,
                include_type_counts=False,
                include_related=False,
                include_latest_run=False,
            )
            lean_ms = (time.perf_counter() - started) * 1000.0
        finally:
            event.remove(db_session.bind, "before_cursor_execute", _count_lean)

        assert len(lean_stmts) < len(full_stmts)
        assert len(lean_rt.objects) == len(full_rt.objects) == 50
        assert [(o.id, o.state) for o in lean_rt.objects] == [
            (o.id, o.state) for o in full_rt.objects
        ]
        assert lean_rt.total is None
        assert lean_ms < 500.0, f"lean operational runtime took {lean_ms:.1f}ms"

        # 3. Entities page query at 5,000 operational records stays fast.
        started = time.perf_counter()
        vis = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="op_type_00",
        )
        page_rows = vis.page(
            order=parse_entity_order("updated_at:desc", definitions_by_name={}),
            limit=200,
            offset=0,
        )
        page_ms = (time.perf_counter() - started) * 1000.0
        assert len(page_rows) == 200
        assert page_ms < 500.0, f"entities page took {page_ms:.1f}ms"
        # Touch text() import check is clean via EXPLAIN above; assert DB healthy.
        assert db_session.execute(text("SELECT 1")).scalar_one() == 1
