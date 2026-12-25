"""The facet-summary chunk scan reads indexes only, never value or entity heap rows.

The scan once read a heap block for every candidate row twice (the
ordered fetch and a re-fetch by entity), so on a large property no chunk
finished inside its timeout. If the ordered fetch stops being index-only, or the
entity probe loses the shape that lets an index seek it, the refresh is back to
random heap reads per row.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values import facet_summary
from backend.modules.ontology.property_values.facets import _property_value_scope
from backend.tests.api.ontology.test_ontology_entity_property_filters import _seed_schools

pytestmark = pytest.mark.integration


@contextmanager
def _captured_statements(session: Session) -> Iterator[list[tuple[str, object]]]:
    captured: list[tuple[str, object]] = []
    engine = session.get_bind()

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "ontology_property_values" in statement or "FROM entities" in statement:
            captured.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def _plan(owner_engine: Engine, statement: str, parameters: object) -> str:
    """The plan the refresh gets in production, where it runs as the schema owner.

    A fixture-sized table makes a sequential scan the cheapest plan for
    anything, so those are disabled: the question is which index answers it.
    """

    with owner_engine.connect() as connection:
        connection.exec_driver_sql("SET enable_seqscan = off")
        connection.exec_driver_sql("SET enable_bitmapscan = off")
        rows = connection.exec_driver_sql(f"EXPLAIN {statement}", parameters).all()
    return "\n".join(row[0] for row in rows)


def test_a_number_chunk_reads_the_covering_index_only_and_probes_entities_by_tenant_arm(
    db_session: Session, project: Project, owner_engine: Engine
) -> None:
    with tenant_scope(project.tenant_id):
        _seed_schools(db_session, project)
        db_session.commit()

    with selected_branch_scope(None):
        scope, tenant_id = _property_value_scope(
            db_session, project.id, operation=None, precomputed_retired_member_ids=frozenset()
        )
        with _captured_statements(db_session) as captured:
            kept, _cursor, exhausted, _ios = facet_summary._run_chunk(
                db_session,
                scope,
                project.id,
                tenant_id,
                "enrollment",
                "number",
                None,
                facet_summary.CHUNK_ROWS,
            )
        assert sorted(kept) == [300, 1200]
        assert exhausted

        value_scan, entity_probe = captured

    value_plan = _plan(owner_engine, *value_scan)
    # One index-only scan per tenant arm.
    assert value_plan.count("Index Only Scan using ix_ontology_prop_values_number") == 2, value_plan
    # ``id`` is an index key: ties on the value need no incremental sort.
    assert "Incremental Sort" not in value_plan, value_plan

    # The entity probe's plan follows table statistics, which fixtures cannot
    # make production-like; at scale it is an index-only scan of the
    # ``(project_id, tenant_id, id)`` cover. What keeps that index usable is
    # the statement's shape: one arm per tenant, each pinning ``tenant_id``,
    # so ``id = ANY`` seeks within the arm. ``tenant_id IS NULL OR tenant_id =
    # :tenant`` would leave only ``project_id`` as the seek key.
    entity_sql = " ".join(entity_probe[0].split())
    arms = entity_sql.split(" UNION ALL ")
    assert len(arms) == 2, entity_sql
    assert any("entities.tenant_id IS NULL" in arm for arm in arms), entity_sql
    assert any("entities.tenant_id = " in arm for arm in arms), entity_sql
    assert all(" OR " not in arm and "entities.id = any(" in arm for arm in arms), entity_sql
