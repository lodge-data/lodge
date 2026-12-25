"""Write-side accounting for the opt-in materialization throughput benches.

The benches time the graph-ready materialization. Production then runs the
typed property-value sidecar as its own run, and that run writes most of the
index entries a source row costs. ``LODGE_BENCH_PROPERTY_INDEX=1`` executes it
through the real worker entry point; ``index_write_snapshot`` and
``report_index_writes`` measure what every hot write table's indexes grew by,
so an index change is judged by the entries and bytes it stops writing.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

#: The tables a materialization writes per source row.
HOT_WRITE_TABLES = (
    "entities",
    "entity_identifier_claims",
    "entity_relationships",
    "entity_tabular_contributions",
    "entity_timeseries_property_refs",
    "ontology_property_provenance",
    "ontology_property_values",
    "tabular_relationship_bundles",
)


def property_index_enabled() -> bool:
    return os.environ.get("LODGE_BENCH_PROPERTY_INDEX") == "1"


def _index_entries(session: Session, project_id: uuid.UUID) -> dict[str, int]:
    """Entries each hot-table index holds for one project's rows.

    A partial index only takes rows its predicate admits, so each index is
    counted with its own predicate.
    """

    entries: dict[str, int] = {}
    for row in session.execute(
        text(
            """
            SELECT t.relname AS table_name, i.relname AS index_name,
                   coalesce(pg_get_expr(x.indpred, x.indrelid), 'true') AS predicate
              FROM pg_index x
              JOIN pg_class i ON i.oid = x.indexrelid
              JOIN pg_class t ON t.oid = x.indrelid
             WHERE t.relname = ANY(:tables)
            """
        ),
        {"tables": list(HOT_WRITE_TABLES)},
    ):
        entries[f"{row.table_name}.{row.index_name}"] = int(
            session.scalar(
                text(
                    # Catalog-sourced table name and index predicate only.
                    f"SELECT count(*) FROM {row.table_name} "  # noqa: S608
                    f"WHERE project_id = :project_id AND ({row.predicate})"
                ),
                {"project_id": project_id},
            )
            or 0
        )
    return entries


def index_write_snapshot(session: Session, project_id: uuid.UUID) -> dict[str, Any]:
    """Index sizes and entries, table write counters and the WAL position."""

    session.execute(text("SELECT pg_stat_force_next_flush()"))
    sizes = {
        f"{row.table_name}.{row.index_name}": int(row.bytes)
        for row in session.execute(
            text(
                """
                SELECT t.relname AS table_name, i.relname AS index_name,
                       pg_relation_size(i.oid) AS bytes
                  FROM pg_index x
                  JOIN pg_class i ON i.oid = x.indexrelid
                  JOIN pg_class t ON t.oid = x.indrelid
                 WHERE t.relname = ANY(:tables)
                """
            ),
            {"tables": list(HOT_WRITE_TABLES)},
        )
    }
    tables = {
        row.relname: (int(row.n_tup_ins), int(row.n_tup_upd), int(row.n_tup_hot_upd))
        for row in session.execute(
            text(
                "SELECT relname, n_tup_ins, n_tup_upd, n_tup_hot_upd "
                "FROM pg_stat_user_tables WHERE relname = ANY(:tables)"
            ),
            {"tables": list(HOT_WRITE_TABLES)},
        )
    }
    wal = session.scalar(text("SELECT pg_current_wal_lsn()::text"))
    entries = _index_entries(session, project_id)
    session.commit()
    return {"sizes": sizes, "entries": entries, "tables": tables, "wal": wal}


def report_index_writes(
    session: Session,
    before: dict[str, Any],
    *,
    project_id: uuid.UUID,
    label: str,
    rows: int,
    seconds: float,
) -> dict[str, Any]:
    """Print and return what the hot tables' indexes took since ``before``.

    Entries written = entries added for inserted rows plus one entry per
    matching index for every non-HOT update (a HOT update writes none).
    """

    after = index_write_snapshot(session, project_id)
    wal_bytes = int(
        session.scalar(
            text("SELECT pg_wal_lsn_diff(cast(:after as pg_lsn), cast(:before as pg_lsn))"),
            {"after": after["wal"], "before": before["wal"]},
        )
        or 0
    )
    per_table: dict[str, dict[str, int]] = {}
    for table in HOT_WRITE_TABLES:
        ins0, upd0, hot0 = before["tables"].get(table, (0, 0, 0))
        ins1, upd1, hot1 = after["tables"].get(table, (0, 0, 0))
        non_hot = (upd1 - upd0) - (hot1 - hot0)
        names = [name for name in after["sizes"] if name.startswith(f"{table}.")]
        live = max((after["entries"].get(f"{table}.{table}_pkey", 0)), 1)
        entries = 0
        for name in names:
            added = after["entries"].get(name, 0) - before["entries"].get(name, 0)
            share = after["entries"].get(name, 0) / live
            entries += max(added, 0) + round(max(non_hot, 0) * share)
        per_table[table] = {
            "indexes": len(names),
            "rows_inserted": ins1 - ins0,
            "non_hot_updates": non_hot,
            "hot_updates": hot1 - hot0,
            "index_entries_written": entries,
            "index_bytes_grown": sum(
                after["sizes"][name] - before["sizes"].get(name, 0) for name in names
            ),
        }
    session.commit()
    summary = {
        "mode": label,
        "rows": rows,
        "elapsed_seconds": round(seconds, 2),
        "rows_per_second": int(rows / seconds) if seconds else None,
        "wal_bytes": wal_bytes,
        "index_entries_written": sum(t["index_entries_written"] for t in per_table.values()),
        "index_bytes_grown": sum(t["index_bytes_grown"] for t in per_table.values()),
        "per_table": per_table,
    }
    print(summary)
    return summary


def run_property_index_child(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    *,
    materialization_run_id: uuid.UUID,
) -> float:
    """Claim and execute the typed-value sidecar run; return its wall seconds."""

    import backend.workers.runtime as worker_runtime
    import backend.workers.tabular_property_index as property_index_worker
    from backend.core.runtime import Claimed, claim_run
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
    from backend.modules.ontology.tabular_mapping.property_index_runs import (
        PROPERTY_INDEX_RUN_KIND,
        schedule_property_index_run,
    )

    @contextmanager
    def bench_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    class _Lease:
        def check(self) -> None:
            return None

        def prepare_terminalization(self) -> None:
            return None

    monkeypatch.setattr(worker_runtime, "get_session", lambda: Session(engine))
    monkeypatch.setattr(property_index_worker, "progress_session", bench_session)
    with Session(engine) as session:
        child = session.exec(
            select(TabularOntologyPropertyIndexRun).where(
                col(TabularOntologyPropertyIndexRun.materialization_run_id)
                == materialization_run_id
            )
        ).one_or_none()
        if child is None:
            # The worker's terminal transition schedules the child; benches
            # that stamp the parent themselves schedule it the same way.
            parent = session.get(TabularOntologyMaterializationRun, materialization_run_id)
            assert parent is not None
            pending = (parent.execution_options or {})["property_index_work_pending"]
            child = schedule_property_index_run(
                session,
                materialization_run=parent,
                rows_total=pending["rows_total"],
                scratch_generation=(
                    uuid.UUID(pending["generation"]) if pending["generation"] else None
                ),
            )
            session.commit()
        claim = claim_run(session, PROPERTY_INDEX_RUN_KIND, child.id)
        assert isinstance(claim, Claimed), claim
        session.commit()
        child_id = child.id
    started = time.perf_counter()
    property_index_worker.execute_property_index_run(
        run_id=child_id,
        lease=_Lease(),  # type: ignore[arg-type]
        lease_token=claim.lease_token,
    )
    elapsed = time.perf_counter() - started
    with Session(engine) as session:
        finished = session.get(TabularOntologyPropertyIndexRun, child_id)
        assert finished is not None and finished.status == "completed", (
            finished.status if finished else None,
            finished.error if finished else None,
        )
    return elapsed


__all__ = [
    "HOT_WRITE_TABLES",
    "index_write_snapshot",
    "property_index_enabled",
    "report_index_writes",
    "run_property_index_child",
]
