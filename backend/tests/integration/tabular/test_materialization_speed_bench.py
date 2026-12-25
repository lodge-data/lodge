"""Opt-in throughput benchmark for row-per-entity tabular materialization.

The production contract this guards: a mid-size table (hundreds of
thousands of rows, ~20 columns, a dozen mapped properties) must
materialize at bulk-write speed, not per-row Python speed. Run with:

    LODGE_RUN_MATERIALIZATION_SPEED_BENCH=1 \
    LODGE_BENCH_ROWS=1000000 \
    pytest backend/tests/integration/tabular/test_materialization_speed_bench.py -s

Set LODGE_BENCH_PROFILE=1 to dump a cProfile of the materialization call.
"""

from __future__ import annotations

import cProfile
import json
import os
import pstats
import resource
import sys
import time
import uuid

import psutil
import pytest
from sqlalchemy import text
from sqlmodel import Session, func, select

import backend.modules.ontology.tabular_mapping as tabular_service
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
from backend.core.runtime import Claimed
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import (
    OntologyPropertyProvenance,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    complete_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.integration.tabular.materialization_bench_accounting import (
    index_write_snapshot,
    property_index_enabled,
    report_index_writes,
    run_property_index_child,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_MATERIALIZATION_SPEED_BENCH") != "1",
        reason="set LODGE_RUN_MATERIALIZATION_SPEED_BENCH=1 to run the throughput bench",
    ),
]

_ROW_COUNT = int(os.environ.get("LODGE_BENCH_ROWS", "100000"))
_PROPERTY_COLUMNS = 12
_EXTRA_COLUMNS = 6


def _game_rows(count: int) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for index in range(count):
        rows.append(
            {
                "game_id": f"G{index:08d}",
                "game_name": f"Game {index:08d}",
                **{
                    f"stat_{p:02d}": str((index * 31 + p * 7) % 100_000)
                    for p in range(_PROPERTY_COLUMNS)
                },
                **{f"extra_{p:02d}": f"x{(index + p) % 977}" for p in range(_EXTRA_COLUMNS)},
            }
        )
    return rows


def test_row_per_entity_materialization_throughput(
    engine,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    # A REAL committing session, deliberately not the savepointed db_session
    # fixture: production phase commits make earlier writes visible to the
    # parallel finalize connections, and the bench must exercise exactly that
    # (a never-committed outer transaction would silently turn the sharded
    # set-based inserts into no-ops).
    from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _create_user

    db_session = Session(engine)
    request.addfinalizer(db_session.close)
    admin_user = _create_user(
        db_session,
        email=f"bench-{uuid.uuid4().hex[:8]}@test.local",
        is_admin=True,
    )
    project = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Bench Project",
        description="materialization speed bench",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.commit()
    write_batch_size = int(os.environ.get("LODGE_BENCH_WRITE_BATCH_SIZE", "10000"))
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", write_batch_size)
    rows = _game_rows(_ROW_COUNT)
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="bench_games_raw",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "game_id", "type": "TEXT"},
            {"name": "game_name", "type": "TEXT"},
            *[{"name": f"stat_{p:02d}", "type": "TEXT"} for p in range(_PROPERTY_COLUMNS)],
            *[{"name": f"extra_{p:02d}", "type": "TEXT"} for p in range(_EXTRA_COLUMNS)],
        ],
        row_count=len(rows),
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="bench_games_raw → basketball_game",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "basketball_game",
            "identity_columns": ["game_id"],
            "name_column": "game_name",
            "property_provenance_mode": "row",
            "profile_consolidation_mode": "deferred",
            "property_mappings": [
                {"property": f"stat_{p:02d}", "column": f"stat_{p:02d}", "type": "number"}
                for p in range(_PROPERTY_COLUMNS)
            ],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="basketball_game",
            display_name="Basketball game",
            properties=[],
        )
    )
    db_session.add(table)
    db_session.add(mapping)
    db_session.commit()

    queued = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run_id = queued.id
    db_session.commit()
    with Session(engine) as claim_session:
        claim = claim_materialization_run(claim_session, run_id=run_id)
        claim_session.commit()
    assert isinstance(claim, Claimed)
    db_session.expire_all()
    run = db_session.get(type(queued), run_id)
    assert run is not None

    monkeypatch.setattr(
        tabular_service,
        "open_row_stream",
        fake_open_row_stream_by_table({table.id: rows}, batch_size=5000),
    )

    terminal_state = MaterializationTerminalState()
    profiler = cProfile.Profile() if os.environ.get("LODGE_BENCH_PROFILE") == "1" else None
    stage_marks: dict[str, float] = {}
    phase_commits = 0

    def mark_stage(stage: str, done: int | None, total: int | None) -> None:
        stage_marks.setdefault(stage, time.perf_counter())

    def phase_checkpoint() -> None:
        nonlocal phase_commits
        db_session.commit()
        phase_commits += 1

    dropped_indexes = [
        name.strip()
        for name in os.environ.get("LODGE_BENCH_DROP_INDEXES", "").split(",")
        if name.strip()
    ]
    if dropped_indexes:
        # Index-diet experimentation: measure the write-side cost of specific
        # indexes by dropping them before the run. Names are validated as
        # identifiers; measurement-only, never set in the regression config.
        from sqlalchemy import text as sa_text

        for index_name in dropped_indexes:
            assert index_name.replace("_", "").isalnum(), index_name
            db_session.execute(sa_text(f"DROP INDEX IF EXISTS {index_name}"))
        db_session.commit()
        print({"dropped_indexes": dropped_indexes})

    index_before = index_write_snapshot(db_session, project.id)
    process = psutil.Process()
    rss_before_mb = process.memory_info().rss / (1024 * 1024)
    maxrss_scale = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024
    maxrss_before_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * maxrss_scale
    wal_start = db_session.scalar(text("SELECT pg_current_wal_lsn()::text"))
    started = time.perf_counter()
    if profiler is not None:
        profiler.enable()
    run = tabular_service.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        include_inferred_relationships=False,
        existing_run=run,
        progress_callback=mark_stage,
        deferred_terminal_state=terminal_state,
        # Commit at phase boundaries like the worker does; the parallel
        # finalize lanes read the committed entities from new connections.
        phase_checkpoint=phase_checkpoint,
    )
    if profiler is not None:
        profiler.disable()
    db_session.commit()
    elapsed = time.perf_counter() - started
    rss_after_mb = process.memory_info().rss / (1024 * 1024)
    maxrss_after_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * maxrss_scale
    wal_bytes = int(
        db_session.scalar(
            text("SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), cast(:start as pg_lsn))"),
            {"start": wal_start},
        )
        or 0
    )

    status, error = terminal_state.require()
    assert error is None, f"terminal error: {error}"
    assert status == "completed"

    entity_count = db_session.scalar(
        select(func.count()).select_from(Entity).where(Entity.source_mapping_id == mapping.id)
    )
    provenance_count = db_session.scalar(
        select(func.count())
        .select_from(OntologyPropertyProvenance)
        .where(OntologyPropertyProvenance.project_id == project.id)
    )
    projection = db_session.exec(
        select(OntologyProjectionRun)
        .where(OntologyProjectionRun.project_id == project.id)
        .order_by(OntologyProjectionRun.started_at.desc())  # type: ignore[arg-type]
    ).first()
    timings = None
    if projection is not None:
        timings = (projection.metadata_json or {}).get("tabular_materialization_stage_timings_sec")
    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

    typed_count = db_session.scalar(
        select(func.count())
        .select_from(OntologyPropertyValue)
        .where(OntologyPropertyValue.project_id == project.id)
    )
    property_index_run = db_session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            TabularOntologyPropertyIndexRun.materialization_run_id == run.id
        )
    ).one()
    stage_payload = run.execution_options.get("stage_timings", {})
    run_stage = "total_before_completion"
    graph_ready = stage_marks.get("graph_ready_indexing_properties")
    print(
        {
            "rows": _ROW_COUNT,
            "write_batch_size": write_batch_size,
            "elapsed_seconds": round(elapsed, 2),
            "graph_ready_seconds": round(graph_ready - started, 2) if graph_ready else None,
            "rows_per_second": int(_ROW_COUNT / elapsed),
            "entities": entity_count,
            "provenance_rows": provenance_count,
            "typed_value_rows": typed_count,
            "property_index_status": property_index_run.status,
            "rss_before_mb": round(rss_before_mb, 1),
            "rss_after_mb": round(rss_after_mb, 1),
            "maxrss_delta_mb": round(maxrss_after_mb - maxrss_before_mb, 1),
            "wal_bytes": wal_bytes,
            "phase_commits": phase_commits,
            "run_cpu_seconds": stage_payload.get("cpu_seconds", {}).get(run_stage),
            "run_db_calls": stage_payload.get("db_calls", {}).get(run_stage),
            "run_db_seconds": stage_payload.get("db_seconds", {}).get(run_stage),
            "run_rss_start_mb": stage_payload.get("rss_start_mb", {}).get(run_stage),
            "run_rss_end_mb": stage_payload.get("rss_end_mb", {}).get(run_stage),
            "run_rss_peak_mb": stage_payload.get("rss_peak_mb", {}).get(run_stage),
            "telemetry_json_bytes": len(json.dumps(stage_payload)),
            "output_identity_count": entity_count,
            "output_property_rows": provenance_count,
        }
    )
    if os.environ.get("LODGE_BENCH_IDEMPOTENT_RERUN") == "1":
        complete_materialization_run(
            db_session,
            run_id=run.id,
            lease_token=claim.lease_token,
            status="completed",
        )
        db_session.commit()
        db_session.execute(text("SELECT pg_stat_force_next_flush()"))
        relation_stats_before = {
            name: (inserted, updated, deleted)
            for name, inserted, updated, deleted in db_session.execute(
                text("SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables")
            )
        }
        rerun_queued = enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        db_session.commit()
        with Session(engine) as claim_session:
            rerun_claim = claim_materialization_run(claim_session, run_id=rerun_queued.id)
            claim_session.commit()
        assert isinstance(rerun_claim, Claimed)
        db_session.expire_all()
        rerun = db_session.get(type(rerun_queued), rerun_queued.id)
        assert rerun is not None
        rerun_terminal = MaterializationTerminalState()
        rerun_commits_before = phase_commits
        rerun_wal_start = db_session.scalar(text("SELECT pg_current_wal_lsn()::text"))
        rerun_started = time.perf_counter()
        rerun = tabular_service.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            include_inferred_relationships=False,
            existing_run=rerun,
            progress_callback=mark_stage,
            deferred_terminal_state=rerun_terminal,
            phase_checkpoint=phase_checkpoint,
        )
        db_session.commit()
        rerun_elapsed = time.perf_counter() - rerun_started
        rerun_wal_bytes = int(
            db_session.scalar(
                text("SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), cast(:start as pg_lsn))"),
                {"start": rerun_wal_start},
            )
            or 0
        )
        rerun_status, rerun_error = rerun_terminal.require()
        assert rerun_error is None, f"terminal error: {rerun_error}"
        assert rerun_status == "completed"
        db_session.execute(text("SELECT pg_stat_force_next_flush()"))
        relation_stats_after = {
            name: (inserted, updated, deleted)
            for name, inserted, updated, deleted in db_session.execute(
                text("SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables")
            )
        }
        relation_write_deltas = {
            name: {
                "inserts": after[0] - relation_stats_before.get(name, (0, 0, 0))[0],
                "updates": after[1] - relation_stats_before.get(name, (0, 0, 0))[1],
                "deletes": after[2] - relation_stats_before.get(name, (0, 0, 0))[2],
            }
            for name, after in relation_stats_after.items()
            if after != relation_stats_before.get(name, (0, 0, 0))
        }
        for relation_name in ("entities", "entity_tabular_contributions"):
            before = relation_stats_before.get(relation_name, (0, 0, 0))
            after = relation_stats_after.get(relation_name, before)
            assert after == before, (
                f"identical rerun physically rewrote {relation_name}: "
                f"before={before}, after={after}"
            )
        rerun_payload = rerun.execution_options.get("stage_timings", {})
        print(
            {
                "mode": "idempotent_rerun",
                "rows": _ROW_COUNT,
                "write_batch_size": write_batch_size,
                "elapsed_seconds": round(rerun_elapsed, 2),
                "wal_bytes": rerun_wal_bytes,
                "phase_commits": phase_commits - rerun_commits_before,
                "run_cpu_seconds": rerun_payload.get("cpu_seconds", {}).get(run_stage),
                "run_db_calls": rerun_payload.get("db_calls", {}).get(run_stage),
                "run_db_seconds": rerun_payload.get("db_seconds", {}).get(run_stage),
                "run_rss_start_mb": rerun_payload.get("rss_start_mb", {}).get(run_stage),
                "run_rss_end_mb": rerun_payload.get("rss_end_mb", {}).get(run_stage),
                "run_rss_peak_mb": rerun_payload.get("rss_peak_mb", {}).get(run_stage),
                "relation_write_deltas": relation_write_deltas,
            }
        )
        rerun_seconds = rerun_payload.get("seconds", {})
        if isinstance(rerun_seconds, dict):
            for name, seconds in sorted(rerun_seconds.items(), key=lambda item: -float(item[1]))[
                :20
            ]:
                print(
                    "  rerun",
                    name,
                    {
                        "wall": seconds,
                        "cpu": rerun_payload.get("cpu_seconds", {}).get(name),
                        "db_calls": rerun_payload.get("db_calls", {}).get(name),
                        "db_seconds": rerun_payload.get("db_seconds", {}).get(name),
                        "calls": rerun_payload.get("calls", {}).get(name),
                        "items": rerun_payload.get("items", {}).get(name),
                    },
                )
    if timings:
        top = sorted(timings.items(), key=lambda kv: -kv[1])[:14]
        for name, seconds in top:
            print(f"  {name}: {seconds:.2f}s")
    if profiler is not None:
        stats = pstats.Stats(profiler)
        stats.sort_stats("cumulative")
        stats.dump_stats("/tmp/materialization_bench.prof")
        stats.print_stats(35)

    assert entity_count == _ROW_COUNT
    # Worker-backed materialization ends at graph-ready and leaves the
    # high-volume typed filter sidecar to its independently recoverable run.
    assert typed_count == 0
    assert property_index_run.status == "queued"
    assert property_index_run.rows_total == _ROW_COUNT
    if property_index_enabled():
        index_seconds = run_property_index_child(engine, monkeypatch, materialization_run_id=run.id)
        report_index_writes(
            db_session,
            index_before,
            project_id=project.id,
            label="graph_ready_plus_property_index",
            rows=_ROW_COUNT,
            seconds=elapsed + index_seconds,
        )
    db_session.close()


def test_relationship_heavy_materialization_throughput(
    engine,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    """The REAL production shape: wide properties plus FK relationship fanout.

    Shaped like a large games mapping that spent most of its time in the
    relationship pre-passes (74 property mappings, 11
    relationship mappings across 6 target types with valid-time stamping).
    Scaled by LODGE_BENCH_ROWS; targets are small reference tables
    materialized first, exactly like teams/conferences/venues.
    """

    from backend.models.knowledge.relationship_type_definitions import (
        RelationshipTypeDefinition,
    )
    from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _create_user

    property_columns = int(os.environ.get("LODGE_BENCH_REL_PROPS", "74"))
    target_specs = [
        ("team", 3, 400),
        ("conference", 3, 40),
        ("division", 2, 12),
        ("league", 1, 4),
        ("venue", 1, 300),
        ("tournament", 1, 30),
    ]

    db_session = Session(engine)
    request.addfinalizer(db_session.close)
    admin_user = _create_user(
        db_session,
        email=f"relbench-{uuid.uuid4().hex[:8]}@test.local",
        is_admin=True,
    )
    project = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Relationship Bench Project",
        description="relationship-heavy materialization bench",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.commit()

    def _materialize(mapping, table, rows):
        def fenced_side_write(operation):
            with Session(engine) as side_session:
                operation(side_session)
                side_session.commit()

        queued = enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )
        db_session.commit()
        with Session(engine) as claim_session:
            claim = claim_materialization_run(claim_session, run_id=queued.id)
            claim_session.commit()
        assert isinstance(claim, Claimed), claim
        db_session.expire_all()
        run = db_session.get(type(queued), queued.id)
        monkeypatch.setattr(
            tabular_service,
            "open_row_stream",
            fake_open_row_stream_by_table({table.id: rows}, batch_size=5000),
        )
        terminal = MaterializationTerminalState()
        run = tabular_service.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            include_inferred_relationships=False,
            existing_run=run,
            deferred_terminal_state=terminal,
            phase_checkpoint=db_session.commit,
            fenced_side_write=fenced_side_write,
        )
        status, error = terminal.require()
        assert error is None, f"terminal error: {error}"
        assert status == "completed"
        # deferred_terminal_state leaves stamping the run row to the caller
        # (the worker actor in production); without it the row stays
        # 'running' and holds one of the project's admission slots, refusing
        # the fourth reference table's claim.
        run.status = "completed"
        run.completed_at = utcnow()
        db_session.add(run)
        db_session.commit()
        return run

    def _reference_table(kind: str, count: int):
        rows = [
            {f"{kind}id": f"{kind[:2].upper()}{index:05d}", "name": f"{kind} {index}"}
            for index in range(count)
        ]
        table = DataTable(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name=f"bench_{kind}s_raw",
            pg_table_name=f"dt_{uuid.uuid4().hex}",
            columns=[
                {"name": f"{kind}id", "type": "TEXT"},
                {"name": "name", "type": "TEXT"},
            ],
            row_count=count,
        )
        mapping = TabularOntologyMapping(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status="active",
            name=f"bench_{kind}s_raw → {kind}",
            schema_fingerprint=schema_fingerprint(table),
            mapping_config={
                "entity_type": kind,
                "identity_columns": [f"{kind}id"],
                "name_column": "name",
                "property_mappings": [],
                "relationship_mappings": [],
                "schema_fingerprint": schema_fingerprint(table),
            },
        )
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=kind,
                display_name=kind,
                properties=[],
            )
        )
        db_session.add(table)
        db_session.add(mapping)
        db_session.commit()
        _materialize(mapping, table, rows)
        return table, mapping, rows

    references = {}
    for kind, _fk_count, cardinality in target_specs:
        references[kind] = _reference_table(kind, cardinality)

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="basketball_game",
            display_name="Basketball game",
            properties=[],
        )
    )
    relationship_mappings = []
    fk_columns = []
    for kind, fk_count, cardinality in target_specs:
        _table, mapping, _rows = references[kind]
        db_session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=f"game_involves_{kind}",
                display_name=f"game involves {kind}",
                from_entity_type="basketball_game",
                to_entity_type=kind,
                cardinality="many_to_many",
                properties=[],
            )
        )
        for slot in range(fk_count):
            column = f"{kind}id_{slot}"
            fk_columns.append((column, kind, cardinality))
            relationship_mappings.append(
                {
                    "source_columns": [column],
                    "relationship_type": f"game_involves_{kind}",
                    "target_mapping_id": str(mapping.id),
                    "valid_from_column": "gamedate",
                    "target_entity_type": kind,
                    "target_datatable_id": str(references[kind][0].id),
                    "target_identity_columns": [f"{kind}id"],
                    "unresolved_target_policy": "skip",
                }
            )
    db_session.commit()

    game_count = _ROW_COUNT
    source_claims_enabled = os.environ.get("LODGE_BENCH_SOURCE_CLAIMS") == "1"
    if (
        source_claims_enabled
        and db_session.exec(
            select(IdentityNamespace).where(
                IdentityNamespace.tenant_id == project.tenant_id,
                IdentityNamespace.name == "gameid",
            )
        ).first()
        is None
    ):
        db_session.add(
            IdentityNamespace(
                tenant_id=project.tenant_id,
                name="gameid",
                display_name="Game ID",
                value_kind="string",
                active=True,
            )
        )
        db_session.commit()
    game_rows = []
    for index in range(game_count):
        row = {
            "gameid": f"G{index:08d}",
            "game_name": f"Game {index:08d}",
            "gamedate": f"20{10 + index % 15}-0{1 + index % 9}-1{index % 9}",
        }
        for column, kind, cardinality in fk_columns:
            row[column] = f"{kind[:2].upper()}{(index * 7 + len(column)) % cardinality:05d}"
        for p in range(property_columns):
            row[f"stat_{p:02d}"] = str((index * 31 + p * 7) % 100_000)
        game_rows.append(row)

    games_table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="bench_rel_games_raw",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "gameid", "type": "TEXT"},
            {"name": "game_name", "type": "TEXT"},
            {"name": "gamedate", "type": "TEXT"},
            *[{"name": column, "type": "TEXT"} for column, _kind, _cardinality in fk_columns],
            *[{"name": f"stat_{p:02d}", "type": "TEXT"} for p in range(property_columns)],
        ],
        row_count=game_count,
    )
    games_mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=games_table.id,
        version=1,
        status="active",
        name="bench_rel_games_raw → basketball_game",
        schema_fingerprint=schema_fingerprint(games_table),
        mapping_config={
            "entity_type": "basketball_game",
            "identity_columns": ["gameid"],
            "name_column": "game_name",
            # Keep scaled-down benchmark runs on the same compact policy that
            # production selects automatically at 50k rows. Otherwise a 10k
            # probe measures inline N-properties provenance and profile
            # consolidation instead of the production graph-ready path.
            "property_provenance_mode": "row",
            "profile_consolidation_mode": "deferred",
            **(
                {
                    "identity_resolution": {
                        "enabled": True,
                        "identifier_claims": [
                            {
                                "namespace": "gameid",
                                "column": "gameid",
                                "role": "entity_unique",
                            }
                        ],
                    }
                }
                if source_claims_enabled
                else {}
            ),
            "property_mappings": [
                {"property": f"stat_{p:02d}", "column": f"stat_{p:02d}", "type": "number"}
                for p in range(property_columns)
            ],
            "relationship_mappings": relationship_mappings,
            "schema_fingerprint": schema_fingerprint(games_table),
        },
    )
    db_session.add(games_table)
    db_session.add(games_mapping)
    db_session.commit()

    dropped_indexes = [
        name.strip()
        for name in os.environ.get("LODGE_BENCH_DROP_INDEXES", "").split(",")
        if name.strip()
    ]
    if dropped_indexes:
        from sqlalchemy import text as sa_text

        for index_name in dropped_indexes:
            assert index_name.replace("_", "").isalnum(), index_name
            db_session.execute(sa_text(f"DROP INDEX IF EXISTS {index_name}"))
        db_session.commit()
        print({"dropped_indexes": dropped_indexes})

    profiler = cProfile.Profile() if os.environ.get("LODGE_BENCH_PROFILE") == "1" else None
    index_before = index_write_snapshot(db_session, project.id)
    started = time.perf_counter()
    if profiler is not None:
        profiler.enable()
    run = _materialize(games_mapping, games_table, game_rows)
    if profiler is not None:
        profiler.disable()
    elapsed = time.perf_counter() - started

    projection = db_session.exec(
        select(OntologyProjectionRun)
        .where(OntologyProjectionRun.project_id == project.id)
        .order_by(OntologyProjectionRun.started_at.desc())  # type: ignore[arg-type]
    ).first()
    timings = (projection.metadata_json or {}).get("tabular_materialization_stage_timings_sec")
    print(
        {
            "shape": "relationship-heavy",
            "rows": game_count,
            "relationship_mappings": len(relationship_mappings),
            "property_mappings": property_columns,
            "elapsed_seconds": round(elapsed, 2),
            "rows_per_second": int(game_count / elapsed),
            "entities": run.entity_count,
            "relationships": run.relationship_count,
        }
    )
    if timings:
        for name, seconds in sorted(timings.items(), key=lambda kv: -kv[1])[:16]:
            print(f"  {name}: {seconds:.2f}s")
    if profiler is not None:
        stats = pstats.Stats(profiler)
        stats.sort_stats("cumulative")
        stats.dump_stats("/tmp/materialization_rel_bench.prof")

    if property_index_enabled():
        index_seconds = run_property_index_child(engine, monkeypatch, materialization_run_id=run.id)
        report_index_writes(
            db_session,
            index_before,
            project_id=project.id,
            label="relationship_heavy_plus_property_index",
            rows=game_count,
            seconds=elapsed + index_seconds,
        )

    if os.environ.get("LODGE_BENCH_RERUN") == "1":
        rerun_started = time.perf_counter()
        rerun = _materialize(games_mapping, games_table, game_rows)
        rerun_elapsed = time.perf_counter() - rerun_started
        rerun_projection = db_session.exec(
            select(OntologyProjectionRun)
            .where(OntologyProjectionRun.project_id == project.id)
            .order_by(OntologyProjectionRun.started_at.desc())  # type: ignore[arg-type]
        ).first()
        rerun_timings = (rerun_projection.metadata_json or {}).get(
            "tabular_materialization_stage_timings_sec"
        )
        print(
            {
                "shape": "relationship-heavy-rerun",
                "rows": game_count,
                "elapsed_seconds": round(rerun_elapsed, 2),
                "rows_per_second": int(game_count / rerun_elapsed),
                "entities": rerun.entity_count,
                "relationships": rerun.relationship_count,
            }
        )
        if rerun_timings:
            for name, seconds in sorted(rerun_timings.items(), key=lambda kv: -kv[1])[:16]:
                print(f"  {name}: {seconds:.2f}s")
        assert rerun.entity_count == game_count
        assert rerun.relationship_count > 0

    assert run.entity_count == game_count
    assert run.relationship_count > 0
    db_session.close()
