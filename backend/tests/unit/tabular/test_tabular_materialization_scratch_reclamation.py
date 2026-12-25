"""Background reclamation of terminal and abandoned materialization scratch."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, text
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation as reaper_module
from backend.core.db.owner_operations import analyze_table
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import (
    MaterializationScratchTelemetry,
    TabularMaterializationJoinPreparationCursor,
    TabularMaterializationPreparedJoinMatch,
    TabularMaterializationRunDeferredEdge,
    TabularMaterializationRunEntity,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_ENTITY_KEY,
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
    delete_terminal_scratch_batch,
    explain_terminal_scratch_reclamation,
)
from backend.tests.support.worker_scratch import db_session as db_session

pytestmark = pytest.mark.integration


def _run(
    session: Session,
    project: Project,
    *,
    status: str,
) -> TabularOntologyMaterializationRun:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Scratch reclamation",
        pg_table_name=f"scratch_reclaim_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=2,
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Scratch reclamation",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"entity_type": "scratch_reclamation", "identity_columns": ["id"]},
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status=status,
    )
    session.add(run)
    session.flush()
    return run


def _key_count(session: Session, run_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(TabularMaterializationRunKey)
            .where(col(TabularMaterializationRunKey.run_id) == run_id)
        )
        or 0
    )


def test_reaper_removes_abandoned_generation_but_not_active_generation(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="running")
    abandoned = RunScratch(db_session, run_id=run.id)
    abandoned.write_keys(KIND_ENTITY_KEY, {"old": False})
    active_generation = uuid.uuid4()
    active = RunScratch(db_session, run_id=run.id, generation=active_generation)
    active.write_keys(KIND_ENTITY_KEY, {"current": False})
    db_session.add(
        TabularMaterializationRunCursor(
            run_id=run.id,
            rows_committed=1,
            batch_seq=1,
            scratch_generation=active_generation,
            stream_fingerprint="a" * 64,
            head_row_keys_checksum="b" * 64,
        )
    )
    db_session.commit()

    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 0
    assert _key_count(db_session, run.id) == 2
    run.status = "queued"
    db_session.add(run)
    db_session.commit()

    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 1
    db_session.commit()
    remaining = list(
        db_session.scalars(
            select(TabularMaterializationRunKey).where(
                col(TabularMaterializationRunKey.run_id) == run.id
            )
        )
    )
    assert [(row.generation, row.key) for row in remaining] == [(active_generation, "current")]
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None and cursor.stream_fingerprint == "a" * 64
    telemetry = db_session.get(MaterializationScratchTelemetry, "keys")
    assert telemetry is not None
    assert telemetry.backlog_estimate == 0


def test_reaper_skips_locked_rows_and_obeys_page_budget(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"a": False, "b": False, "c": False})
    db_session.commit()
    bind = db_session.get_bind()

    with Session(bind) as locker:
        locker.execute(
            text(
                "SELECT 1 FROM tabular_materialization_run_keys "
                "WHERE run_id = :run_id AND key = 'a' FOR UPDATE"
            ),
            {"run_id": run.id},
        )
        with Session(bind) as reaper:
            assert delete_terminal_scratch_batch(reaper, batch_size=1) == 1
            reaper.commit()
        assert _key_count(locker, run.id) == 2
        locker.rollback()

    assert delete_terminal_scratch_batch(db_session, batch_size=10) >= 2
    db_session.commit()
    assert _key_count(db_session, run.id) == 0


def test_reaper_budget_applies_independently_to_each_scratch_table(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    generation = uuid.uuid4()
    scratch = RunScratch(db_session, run_id=run.id, generation=generation)
    scratch.write_keys(KIND_ENTITY_KEY, {"a": False, "b": False})
    scratch.write_entities(
        [
            {
                "ordinal": ordinal,
                "row_key": f"row-{ordinal}",
                "entity_id": uuid.uuid4(),
                "contribution_id": uuid.uuid4(),
                "is_new": True,
                "compiled_existing": False,
                "changed": False,
                "property_purged": False,
            }
            for ordinal in range(2)
        ]
    )
    scratch.write_deferred_edges(
        [
            {
                "ordinal": ordinal,
                "mapping_ordinal": 0,
                "target_row_key": f"target-{ordinal}",
                "payload": {},
            }
            for ordinal in range(2)
        ]
    )
    db_session.commit()

    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 3
    db_session.commit()
    for model in (
        TabularMaterializationRunKey,
        TabularMaterializationRunEntity,
        TabularMaterializationRunDeferredEdge,
    ):
        assert (
            db_session.scalar(
                select(func.count()).select_from(model).where(col(model.run_id) == run.id)
            )
            == 1
        )


def test_reaper_retains_parent_ledger_until_property_child_is_terminal(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"needed-by-child": False})
    child = TabularOntologyPropertyIndexRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=run.mapping_id,
        materialization_run_id=run.id,
        scratch_generation=scratch.generation,
        rows_total=1,
    )
    db_session.add(child)
    db_session.commit()

    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 0
    assert _key_count(db_session, run.id) == 1

    child.status = "completed"
    db_session.add(child)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 1
    assert _key_count(db_session, run.id) == 0


def test_backlog_probe_failure_does_not_stop_other_scratch_tables(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run(db_session, project, status="completed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"key": False})
    scratch.write_entities(
        [
            {
                "ordinal": 0,
                "row_key": "row",
                "entity_id": uuid.uuid4(),
                "contribution_id": uuid.uuid4(),
                "is_new": False,
                "compiled_existing": False,
                "changed": False,
                "property_purged": False,
            }
        ]
    )
    scratch.write_deferred_edges(
        [{"ordinal": 0, "mapping_ordinal": 0, "target_row_key": "target", "payload": {}}]
    )
    db_session.commit()
    probed: list[str] = []
    real_probe = reaper_module._bounded_backlog_estimate

    def fail_keys(session: Session, *, table_name: str, pairs) -> int:
        probed.append(table_name)
        if table_name == "tabular_materialization_run_keys":
            raise RuntimeError("probe failed")
        return real_probe(session, table_name=table_name, pairs=pairs)

    monkeypatch.setattr(reaper_module, "_bounded_backlog_estimate", fail_keys)

    assert delete_terminal_scratch_batch(db_session, batch_size=10) == 3
    assert set(probed) == {
        "tabular_materialization_run_deferred_edges",
        "tabular_materialization_run_entities",
        "tabular_materialization_run_keys",
        "tabular_materialization_run_relationship_observations",
        "tabular_materialization_prepared_rows",
        "tabular_materialization_prepared_join_matches",
    }
    keys_telemetry = db_session.get(MaterializationScratchTelemetry, "keys")
    assert keys_telemetry is not None
    assert keys_telemetry.errors == 1


def test_reaper_drains_join_matches_before_removing_completion_cursor(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    generation = uuid.uuid4()
    db_session.add(
        TabularMaterializationJoinPreparationCursor(
            run_id=run.id,
            generation=generation,
            context_fingerprint="a" * 64,
            relationship_count=1,
            match_count=2,
            preparation_complete=True,
        )
    )
    for source_ordinal in range(2):
        db_session.add(
            TabularMaterializationPreparedJoinMatch(
                run_id=run.id,
                generation=generation,
                relationship_ordinal=0,
                source_ordinal=source_ordinal,
                first_join_ordinal=source_ordinal,
                identity_hash=f"hash-{source_ordinal}",
                identity_json={"id": str(source_ordinal)},
            )
        )
    db_session.commit()

    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 1
    db_session.commit()
    partial = db_session.get(TabularMaterializationJoinPreparationCursor, run.id)
    assert partial is not None and partial.preparation_complete is False
    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 1
    db_session.commit()
    assert db_session.get(TabularMaterializationJoinPreparationCursor, run.id) is None


def test_reaper_plan_uses_run_leading_scratch_index(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"plan": False})
    db_session.flush()
    db_session.execute(text("SET LOCAL enable_seqscan = off"))

    plan = explain_terminal_scratch_reclamation(
        db_session,
        table_name="tabular_materialization_run_keys",
        batch_size=100,
    )

    rendered = json.dumps(plan)
    assert "tabular_materialization_run_keys_pkey" in rendered
    assert "tabular_ontology_materialization_runs_pkey" in rendered
    # The real delete plan must not sort a whole generation by heap location.
    assert "candidate.ctid" not in str(_sort_keys(plan))


@pytest.mark.skipif(
    os.environ.get("LODGE_RUN_MILLION_ROW_BENCH") != "1",
    reason="explicit million-row reaper benchmark",
)
def test_reaper_million_row_backlog_remains_page_bounded(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    generation = uuid.uuid4()
    db_session.execute(
        text(
            "INSERT INTO tabular_materialization_run_keys "
            "(run_id,generation,kind,key,is_new) "
            "SELECT :run_id,:generation,'entity_key',sequence::text,false "
            "FROM generate_series(1, 1000000) sequence"
        ),
        {"run_id": run.id, "generation": generation},
    )
    analyze_table(db_session, "tabular_materialization_run_keys")
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    started = time.perf_counter()

    assert delete_terminal_scratch_batch(db_session, batch_size=10_000) == 10_000
    elapsed = time.perf_counter() - started
    assert _key_count(db_session, run.id) == 990_000
    assert elapsed < 30
    print(json.dumps({"backlog_rows": 1_000_000, "page_rows": 10_000, "elapsed_sec": elapsed}))

    plan = explain_terminal_scratch_reclamation(
        db_session,
        table_name="tabular_materialization_run_keys",
        batch_size=10_000,
    )
    rendered = json.dumps(plan)
    assert "tabular_materialization_run_keys_pkey" in rendered
    assert '"Relation Name": "tabular_materialization_run_keys", "Alias": "candidate"' in rendered


def test_reaper_retains_recent_failed_checkpoint_for_retry(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="failed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"a": False, "b": False})
    cursor = TabularMaterializationRunCursor(
        run_id=run.id,
        rows_committed=2,
        batch_seq=1,
        scratch_generation=scratch.generation,
        stream_fingerprint="a" * 64,
        head_row_keys_checksum="b" * 64,
    )
    db_session.add(cursor)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 0
    db_session.commit()
    db_session.refresh(cursor)
    assert cursor.stream_fingerprint == "a" * 64
    assert _key_count(db_session, run.id) == 2


def test_reaper_reclaims_expired_failed_checkpoint(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="failed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"expired": False})
    run.completed_at = utcnow() - timedelta(hours=25)
    db_session.add(run)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 1
    assert _key_count(db_session, run.id) == 0


def test_reaper_serializes_with_run_recovery(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="failed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"retained": False})
    db_session.commit()
    with Session(db_session.get_bind()) as recovery:
        recovery.execute(
            text("UPDATE tabular_ontology_materialization_runs SET status='queued' WHERE id=:id"),
            {"id": run.id},
        )
        with Session(db_session.get_bind()) as reaper:
            assert delete_terminal_scratch_batch(reaper, batch_size=1) == 0
            reaper.commit()
        recovery.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 0
    assert _key_count(db_session, run.id) == 1


def _sort_keys(value):
    if isinstance(value, dict):
        return [value.get("Sort Key", []), *(_sort_keys(v) for v in value.values())]
    if isinstance(value, list):
        return [_sort_keys(item) for item in value]
    return []


def test_scheduled_reclamation_waits_for_active_runs(
    db_session: Session,
    project: Project,
) -> None:
    from backend.core.ops.tasks.system.materialization_scratch_reclamation import (
        run_scheduled_materialization_scratch_reclamation,
    )

    finished = _run(db_session, project, status="completed")
    RunScratch(db_session, run_id=finished.id).write_keys(KIND_ENTITY_KEY, {"a": False})
    active = _run(db_session, project, status="running")
    db_session.commit()

    assert run_scheduled_materialization_scratch_reclamation(db_session) == 0
    assert _key_count(db_session, finished.id) == 1

    active.status = "completed"
    db_session.add(active)
    db_session.commit()
    assert run_scheduled_materialization_scratch_reclamation(db_session) == 1
    db_session.commit()
    assert _key_count(db_session, finished.id) == 0


def test_reaper_reclaims_eligible_pairs_and_leaves_ineligible_ones(
    db_session: Session,
    project: Project,
) -> None:
    retained = _run(db_session, project, status="failed")
    RunScratch(db_session, run_id=retained.id).write_keys(
        KIND_ENTITY_KEY, {f"retained-{i}": False for i in range(50)}
    )
    finished = _run(db_session, project, status="completed")
    finished_scratch = RunScratch(db_session, run_id=finished.id)
    finished_scratch.write_keys(KIND_ENTITY_KEY, {"done-a": False, "done-b": False})
    db_session.commit()

    pairs = reaper_module._EligiblePairs(db_session, "tabular_materialization_run_keys")

    assert list(pairs) == [(finished.id, finished_scratch.generation)]
    assert delete_terminal_scratch_batch(db_session, batch_size=100) == 2
    db_session.commit()
    assert _key_count(db_session, finished.id) == 0
    assert _key_count(db_session, retained.id) == 50


def test_pair_enumeration_is_a_primary_key_skip_scan(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project, status="completed")
    RunScratch(db_session, run_id=run.id).write_keys(KIND_ENTITY_KEY, {"plan": False})
    db_session.flush()
    db_session.execute(text("SET LOCAL enable_seqscan = off"))

    plan = db_session.execute(
        text(
            "EXPLAIN (FORMAT JSON) "
            + reaper_module._scratch_pairs_sql("tabular_materialization_run_keys")
        )
    ).scalar_one()

    rendered = json.dumps(plan)
    assert '"Node Type": "Recursive Union"' in rendered
    assert "tabular_materialization_run_keys_pkey" in rendered


def test_reaper_statements_run_under_a_timeout_that_is_restored(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run(db_session, project, status="completed")
    RunScratch(db_session, run_id=run.id).write_keys(KIND_ENTITY_KEY, {"a": False})
    db_session.commit()
    db_session.execute(text("SET LOCAL statement_timeout = '7min'"))
    seen: list[str] = []
    real_pairs = reaper_module._scratch_pairs

    def recording_pairs(session: Session, table_name: str):
        setting = text("SELECT current_setting('statement_timeout')")
        seen.append(session.execute(setting).scalar_one())
        return real_pairs(session, table_name)

    monkeypatch.setattr(reaper_module, "_scratch_pairs", recording_pairs)

    assert delete_terminal_scratch_batch(db_session, batch_size=10) == 1
    assert set(seen) == {"30s"}
    assert (
        db_session.execute(text("SELECT current_setting('statement_timeout')")).scalar_one()
        == "7min"
    )


def test_spent_tick_budget_leaves_remaining_tables_for_the_next_tick(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    run = _run(db_session, project, status="completed")
    RunScratch(db_session, run_id=run.id).write_keys(KIND_ENTITY_KEY, {"later": False})
    db_session.commit()
    monkeypatch.setattr(reaper_module, "_TICK_BUDGET_SECONDS", -1.0)

    with caplog.at_level("WARNING", logger=reaper_module.logger.name):
        assert delete_terminal_scratch_batch(db_session, batch_size=10) == 0
    assert _key_count(db_session, run.id) == 1
    assert "budget for one tick is spent" in caplog.text

    monkeypatch.setattr(reaper_module, "_TICK_BUDGET_SECONDS", 45.0)
    assert delete_terminal_scratch_batch(db_session, batch_size=10) == 1
    assert _key_count(db_session, run.id) == 0


def test_eligibility_is_evaluated_only_as_far_as_the_page_needs(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = [_run(db_session, project, status="completed") for _ in range(3)]
    for run in runs:
        RunScratch(db_session, run_id=run.id).write_keys(
            KIND_ENTITY_KEY, {f"{run.id}-{i}": False for i in range(4)}
        )
    db_session.commit()
    monkeypatch.setattr(reaper_module, "_PAIR_CHUNK", 1)
    table = "tabular_materialization_run_keys"
    pairs = reaper_module._EligiblePairs(db_session, table)

    assert reaper_module._reclaim_page(db_session, table, pairs, batch_size=4) == 4
    assert pairs._evaluated == 1
    assert reaper_module._bounded_backlog_estimate(db_session, table_name=table, pairs=pairs) == 8
    assert pairs._evaluated == 3


def test_recovery_pin_probe_uses_the_checkpoint_index(
    db_session: Session,
    project: Project,
) -> None:
    # Production shape: one mapping with hundreds of runs, a few pinning a
    # checkpoint. The pin probe must look the checkpoint up, not filter them all.
    run = _run(db_session, project, status="completed")
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ENTITY_KEY, {"pinned": False})
    for index in range(800):
        options = (
            {"bounded_recovery": {"checkpoint_run_id": str(uuid.uuid4())}}
            if index % 40 == 0
            else {}
        )
        db_session.add(
            TabularOntologyMaterializationRun(
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                datatable_id=run.datatable_id,
                mapping_id=run.mapping_id,
                schema_fingerprint=run.schema_fingerprint,
                status="completed",
                execution_options=options,
            )
        )
    db_session.flush()
    analyze_table(db_session, "tabular_ontology_materialization_runs")

    plan = reaper_module._execute_eligibility(
        db_session,
        "EXPLAIN (FORMAT JSON) "
        + reaper_module._eligible_among_sql("tabular_materialization_run_keys"),
        reaper_module._pair_params([(run.id, scratch.generation)]),
    ).scalar_one()

    assert "ix_tabular_ontology_runs_recovery_checkpoint" in json.dumps(plan)
