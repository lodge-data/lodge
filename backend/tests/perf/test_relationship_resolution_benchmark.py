"""Opt-in old-vs-windowed direct-target resolution benchmark."""

from __future__ import annotations

import os
import tracemalloc
import uuid
from dataclasses import dataclass
from multiprocessing import get_context
from multiprocessing.connection import Connection
from time import perf_counter, process_time
from typing import Any

import pytest
from sqlalchemy import create_engine, event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import _ResolvedRelationshipMapping
from backend.modules.ontology.tabular_mapping.materialization import row_prefetch
from backend.modules.ontology.tabular_mapping.materialization.direct_target_window import (
    DirectTargetWindow,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    row_relationship_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_relationship_target_entities,
)
from backend.tests.perf.relationship_benchmark_memory import PeakRssSampler
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping

pytestmark = pytest.mark.skipif(
    os.environ.get("LODGE_RUN_RELATIONSHIP_RESOLUTION_BENCHMARK") != "1",
    reason="set LODGE_RUN_RELATIONSHIP_RESOLUTION_BENCHMARK=1",
)

_ROWS = int(os.environ.get("LODGE_RELATIONSHIP_BENCHMARK_ROWS", "2500"))
_BATCH = int(os.environ.get("LODGE_RELATIONSHIP_BENCHMARK_BATCH", "500"))
_RELATIONSHIPS = int(os.environ.get("LODGE_RELATIONSHIP_BENCHMARK_RELATIONSHIPS", "4"))
_FILLER_COLUMNS = int(os.environ.get("LODGE_RELATIONSHIP_BENCHMARK_FILLER_COLUMNS", "64"))
_DIRECT_MODE = os.environ.get("LODGE_RELATIONSHIP_BENCHMARK_MODE", "both")
_TRACE_MEMORY = os.environ.get("LODGE_RELATIONSHIP_BENCHMARK_TRACEMALLOC") == "1"


@dataclass(frozen=True)
class _Measurement:
    wall_seconds: float
    cpu_seconds: float
    peak_bytes: int
    peak_rss_bytes: int
    source_rows_decoded: int
    lookup_queries: int
    ddl_queries: int
    peak_target_identities: int
    checksum: int
    sql_timings: tuple[tuple[str, int, float], ...]
    stage_timings: tuple[tuple[str, float], ...]


def _row(index: int) -> dict[str, Any]:
    return {
        "id": index,
        **{f"target_{rel}": f"target-{rel}-{index}" for rel in range(_RELATIONSHIPS)},
        **{f"payload_{column}": "x" * 32 for column in range(_FILLER_COLUMNS)},
    }


def _measure(operation) -> _Measurement:
    rss_sampler = PeakRssSampler()
    rss_sampler.start()
    if _TRACE_MEMORY:
        tracemalloc.start()
    started = perf_counter()
    cpu_started = process_time()
    try:
        (
            source_rows,
            lookup_queries,
            ddl_queries,
            peak_identities,
            checksum,
            sql_timings,
            stage_timings,
        ) = operation()
        peak_bytes = tracemalloc.get_traced_memory()[1] if _TRACE_MEMORY else 0
    finally:
        if _TRACE_MEMORY:
            tracemalloc.stop()
        rss_sampler.stop()
    return _Measurement(
        wall_seconds=perf_counter() - started,
        cpu_seconds=process_time() - cpu_started,
        peak_bytes=peak_bytes,
        peak_rss_bytes=rss_sampler.peak_bytes,
        source_rows_decoded=source_rows,
        lookup_queries=lookup_queries,
        ddl_queries=ddl_queries,
        peak_target_identities=peak_identities,
        checksum=checksum,
        sql_timings=sql_timings,
        stage_timings=stage_timings,
    )


def _resolved_direct_relationships(
    session: Session,
    target_mapping: TabularOntologyMapping,
) -> tuple[DirectTargetWindow, list[_ResolvedRelationshipMapping]]:
    window = DirectTargetWindow(
        session,
        target_mapping=target_mapping,
        tenant_id=target_mapping.tenant_id,
        project_id=target_mapping.project_id,
        target_identity_columns=["id"],
    )
    resolved = [
        _ResolvedRelationshipMapping(
            relationship={
                "relationship_type": f"relationship_{rel_index}",
                "source_columns": [f"target_{rel_index}"],
                "target_identity_columns": ["id"],
            },
            target_mapping=target_mapping,
            target_entities_by_row_key={},
            direct_target_entities_by_identity=window,
        )
        for rel_index in range(_RELATIONSHIPS)
    ]
    return window, resolved


def _actual_postgres_operation(
    session: Session,
    target_mapping: TabularOntologyMapping,
    *,
    mode: str,
):
    query_count = 0
    ddl_count = 0
    pending_queries: list[tuple[str, float]] = []
    sql_stats: dict[str, tuple[int, float]] = {}

    def query_kind(statement: str) -> str:
        normalized = " ".join(statement.upper().split())
        if normalized.startswith("CREATE TEMPORARY TABLE"):
            return "temporary_table_create"
        if "MATCHED_CONTRIBUTIONS AS MATERIALIZED" in normalized:
            return "windowed_target_lookup"
        if "FROM ENTITY_TABULAR_CONTRIBUTIONS" in normalized:
            return "baseline_contribution_lookup"
        if "FROM ENTITIES" in normalized:
            return "baseline_entity_hydration"
        return normalized.split(" ", 1)[0].lower()

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        nonlocal query_count, ddl_count
        query_count += 1
        pending_queries.append((query_kind(statement), perf_counter()))
        if statement.lstrip().upper().startswith(("CREATE ", "DROP ", "ANALYZE ")):
            ddl_count += 1

    def capture_complete(_conn, _cursor, _statement, _parameters, _context, _executemany):
        kind, started = pending_queries.pop()
        count, seconds = sql_stats.get(kind, (0, 0.0))
        sql_stats[kind] = (count + 1, seconds + perf_counter() - started)

    event.listen(session.get_bind(), "before_cursor_execute", capture)
    event.listen(session.get_bind(), "after_cursor_execute", capture_complete)

    def operation() -> tuple[
        int,
        int,
        int,
        int,
        int,
        tuple[tuple[str, int, float], ...],
        tuple[tuple[str, float], ...],
    ]:
        nonlocal query_count, ddl_count
        source_rows = checksum = peak_identities = 0
        stage_seconds: dict[str, float] = {}
        try:
            if mode == "baseline":
                stage_started = perf_counter()
                target_keys: set[str] = set()
                for index in range(_ROWS):
                    row = _row(index)
                    source_rows += 1
                    for rel_index in range(_RELATIONSHIPS):
                        target_keys.add(
                            _row_key(
                                target_mapping.datatable_id,
                                {"id": row[f"target_{rel_index}"]},
                            )
                        )
                stage_seconds["source_discovery"] = perf_counter() - stage_started
                stage_started = perf_counter()
                endpoints = _load_relationship_target_entities(
                    session,
                    target_mapping=target_mapping,
                    target_row_keys=target_keys,
                    tenant_id=target_mapping.tenant_id,
                    project_id=target_mapping.project_id,
                )
                stage_seconds["target_lookup"] = perf_counter() - stage_started
                peak_identities = len(target_keys)
                stage_started = perf_counter()
                for index in range(_ROWS):
                    row = _row(index)
                    source_rows += 1
                    for rel_index in range(_RELATIONSHIPS):
                        endpoint = endpoints[
                            _row_key(
                                target_mapping.datatable_id,
                                {"id": row[f"target_{rel_index}"]},
                            )
                        ]
                        checksum ^= endpoint.id.int
                stage_seconds["row_resolution"] = perf_counter() - stage_started
                return (
                    source_rows,
                    query_count,
                    ddl_count,
                    peak_identities,
                    checksum,
                    tuple((kind, count, seconds) for kind, (count, seconds) in sql_stats.items()),
                    tuple(stage_seconds.items()),
                )

            window, resolved = _resolved_direct_relationships(session, target_mapping)
            for start in range(0, _ROWS, _BATCH):
                stage_started = perf_counter()
                rows = [_row(index) for index in range(start, min(start + _BATCH, _ROWS))]
                source_rows += len(rows)
                stage_seconds["source_decode"] = stage_seconds.get("source_decode", 0.0) + (
                    perf_counter() - stage_started
                )
                stage_started = perf_counter()
                caches = row_prefetch.prefetch_direct_target_windows(
                    rows,
                    resolved_relationship_mappings=resolved,
                )
                stage_seconds["target_lookup"] = stage_seconds.get("target_lookup", 0.0) + (
                    perf_counter() - stage_started
                )
                peak_identities = max(peak_identities, len(window))
                stage_started = perf_counter()
                for offset, row in enumerate(rows, start=start):
                    for resolved_rel in resolved:
                        targets = list(
                            row_relationship_targets(resolved_rel, row=row, row_index=offset)
                        )
                        assert targets[0][1] is not None
                        checksum ^= targets[0][1].id.int
                row_prefetch.release_direct_target_windows(caches)
                stage_seconds["row_resolution"] = stage_seconds.get("row_resolution", 0.0) + (
                    perf_counter() - stage_started
                )
            return (
                source_rows,
                query_count,
                ddl_count,
                peak_identities,
                checksum,
                tuple((kind, count, seconds) for kind, (count, seconds) in sql_stats.items()),
                tuple(stage_seconds.items()),
            )
        finally:
            event.remove(session.get_bind(), "before_cursor_execute", capture)
            event.remove(session.get_bind(), "after_cursor_execute", capture_complete)

    return operation


def _measure_postgres_child(
    mode: str,
    database_url: str,
    mapping_id: str,
    output: Connection,
) -> None:
    engine = create_engine(database_url)
    with Session(engine) as session:
        mapping = session.get(TabularOntologyMapping, uuid.UUID(mapping_id))
        assert mapping is not None
        output.send(
            _measure(
                _actual_postgres_operation(
                    session,
                    mapping,
                    mode=mode,
                )
            )
        )
    engine.dispose()
    output.close()


def _isolated_postgres_measure(
    mode: str,
    database_url: str,
    mapping_id: uuid.UUID,
) -> _Measurement:
    context = get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_measure_postgres_child,
        args=(mode, database_url, str(mapping_id), sender),
    )
    process.start()
    sender.close()
    result = receiver.recv()
    process.join()
    assert process.exitcode == 0
    assert isinstance(result, _Measurement)
    return result


def test_windowed_direct_resolution_includes_postgres_and_endpoint_hydration(
    db_session: Session,
) -> None:
    database_url = str(db_session.get_bind().engine.url)
    engine = create_engine(database_url)
    benchmark_id = uuid.uuid4()
    with Session(engine) as setup:
        owner = User(
            email=f"relationship-benchmark-{benchmark_id}@example.test",
            display_name="Relationship benchmark",
        )
        setup.add(owner)
        setup.flush()
        project = Project(name="Relationship benchmark", owner_id=owner.id)
        setup.add(project)
        # Provisional 0517 DDL until the Step27-owned 0516 migration lands.
        setup.execute(
            text(
                """CREATE INDEX ix_entities_target_endpoint_probe
                ON entities (project_id, tenant_id, entity_type, id)
                INCLUDE (project_branch_id)"""
            )
        )
        setup.commit()
        setup.refresh(project)
        table, mapping = source_mapping(
            setup,
            project,
            entity_type="benchmark_target",
            identity_columns=["id"],
        )
        run = TabularOntologyMaterializationRun(
            tenant_id=None,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="relationship-benchmark",
            status="completed",
        )
        setup.add(run)
        setup.flush()
        for start in range(0, _ROWS * _RELATIONSHIPS, 1000):
            entities = [
                Entity(
                    project_id=project.id,
                    entity_type="benchmark_target",
                    canonical_name=f"Target {index}",
                )
                for index in range(start, min(start + 1000, _ROWS * _RELATIONSHIPS))
            ]
            setup.add_all(entities)
            setup.flush()
            setup.add_all(
                [
                    EntityTabularContribution(
                        project_id=project.id,
                        datatable_id=table.id,
                        mapping_id=mapping.id,
                        materialization_run_id=run.id,
                        entity_id=entity.id,
                        row_key=_row_key(
                            table.id,
                            {"id": (f"target-{index % _RELATIONSHIPS}-{index // _RELATIONSHIPS}")},
                        ),
                        identity_values={
                            "id": (f"target-{index % _RELATIONSHIPS}-{index // _RELATIONSHIPS}")
                        },
                    )
                    for index, entity in zip(
                        range(start, min(start + 1000, _ROWS * _RELATIONSHIPS)),
                        entities,
                    )
                ]
            )
            setup.flush()
        analyze_table(setup, "entity_tabular_contributions")
        analyze_table(setup, "entities")
        setup.commit()
        mapping_id = mapping.id
        project_id = project.id
        owner_id = owner.id

    try:
        baseline = (
            None
            if _DIRECT_MODE == "windowed"
            else _isolated_postgres_measure("baseline", database_url, mapping_id)
        )
        windowed = _isolated_postgres_measure("windowed", database_url, mapping_id)
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
            cleanup.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner_id})
            cleanup.commit()
        engine.dispose()

    assert windowed.source_rows_decoded == _ROWS
    assert windowed.peak_target_identities <= _BATCH * _RELATIONSHIPS
    assert windowed.lookup_queries == (_ROWS + _BATCH - 1) // _BATCH
    assert windowed.ddl_queries == 0
    if baseline is not None:
        assert windowed.checksum == baseline.checksum
        assert baseline.source_rows_decoded == _ROWS * 2
        assert baseline.peak_target_identities == _ROWS * _RELATIONSHIPS
        assert baseline.ddl_queries == 1
        assert windowed.peak_rss_bytes < baseline.peak_rss_bytes
        if _TRACE_MEMORY:
            assert windowed.peak_bytes < baseline.peak_bytes
    print(
        {
            "rows": _ROWS,
            "relationships": _RELATIONSHIPS,
            "filler_columns": _FILLER_COLUMNS,
            "batch_rows": _BATCH,
            "baseline": baseline,
            "windowed": windowed,
        }
    )
