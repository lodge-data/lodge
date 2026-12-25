"""Applying a classification rule scales with the records it covers.

A record-level rule over N entities is applied through the real governance
worker. The test reports per-record cost and the most expensive statement
shapes so regressions in the classification path show up as numbers.
"""

import json
import os
import re
import time
from collections import defaultdict

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.modules.permissions.data_access import governance_worker as worker
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.tests.integration.access.test_access_rules_engine import _actor
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

RECORDS = int(os.environ.get("LODGE_CLASSIFICATION_SCALE_RECORDS", "1000"))
# Prod holds hundreds of thousands of entity lineage edges in other projects.
# Per-write probes into asset_edges must stay index lookups at that size.
BACKGROUND_EDGES = int(os.environ.get("LODGE_CLASSIFICATION_SCALE_EDGES", "300000"))
# One rule over these records costs ~9 ms per record locally.
PER_RECORD_BUDGET_MS = float(os.environ.get("LODGE_CLASSIFICATION_SCALE_BUDGET_MS", "60"))


def _shape(statement: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"'[^']*'|\b\d+\b", "?", statement))[:140]


def test_record_rule_cost_per_record(owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO entities(id,tenant_id,project_id,entity_type,canonical_name,"
                "properties,created_at,updated_at) SELECT gen_random_uuid(),:t,:p,'person',"
                "'person '||g,jsonb_build_object('team','first'),now(),now() "
                "FROM generate_series(1,:n) g"
            ),
            {"t": f.tenant, "p": f.project, "n": RECORDS},
        )
        connection.execute(
            text(
                "INSERT INTO asset_edges(id,upstream_kind,upstream_id,downstream_kind,"
                "downstream_id,edge_type) SELECT gen_random_uuid(),'entity',gen_random_uuid(),"
                "'entity',gen_random_uuid(),'derived_from' FROM generate_series(1,:n)"
            ),
            {"n": BACKGROUND_EDGES},
        )
        connection.execute(text("ANALYZE asset_edges"))
    with system(monkeypatch), Session(owner_engine) as session:
        create_rule(
            session,
            f.project,
            _actor(f),
            name="Whole-record scope",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": ["person"]},
                    "scopes": [
                        {
                            "dimension_id": str(f.dimension),
                            "values": {"source": "constant", "values": ["first"]},
                        }
                    ],
                }
            ),
        )
        session.commit()
    totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    starts: list[float] = []

    def before(conn, cursor, statement, params, context, executemany):
        starts.append(time.perf_counter())

    def after(conn, cursor, statement, params, context, executemany):
        entry = totals[_shape(statement)]
        entry[0] += time.perf_counter() - starts.pop()
        entry[1] += 1

    event.listen(owner_engine, "before_cursor_execute", before)
    event.listen(owner_engine, "after_cursor_execute", after)
    began = time.perf_counter()
    try:
        with system(monkeypatch):
            worker.drain(lambda: Session(owner_engine), max_batches=1000)
    finally:
        event.remove(owner_engine, "before_cursor_execute", before)
        event.remove(owner_engine, "after_cursor_execute", after)
    elapsed = time.perf_counter() - began
    per_record_ms = elapsed / RECORDS * 1000
    top = sorted(totals.items(), key=lambda kv: kv[1][0], reverse=True)[:8]
    print(
        json.dumps(
            {
                "records": RECORDS,
                "edges": BACKGROUND_EDGES,
                "seconds": round(elapsed, 1),
                "per_record_ms": round(per_record_ms, 2),
            }
        )
    )
    for shape, (seconds, count) in top:
        print(json.dumps({"seconds": round(seconds, 2), "calls": count, "sql": shape}))
    with owner_engine.connect() as connection:
        restricted = connection.scalar(
            text(
                "SELECT count(*) FROM entities WHERE project_id=:p AND entity_type='person' "
                "AND access_tuple_id IS NOT NULL"
            ),
            {"p": f.project},
        )
    assert restricted == RECORDS
    assert per_record_ms < PER_RECORD_BUDGET_MS
