"""Actual native storage, source commits and materializer certified delta inputs."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest

from backend.core.tables.transactions import commit_append, commit_snapshot, commit_upsert
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.tabular_mapping.materialization import selected_source
from backend.tests.integration.tabular.test_tabular_materialization_incremental_lifecycle import (
    _facts,
    _run,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _seed_entity_type,
)

pytestmark = pytest.mark.integration


def _row(record, identity, *, region="NA", active=True):
    return dict(
        record_id=record,
        account_id=identity,
        account_name=identity,
        region=region,
        tier="1",
        observed_at="2026-01-01",
        active=active,
    )


@pytest.fixture(params=["row_per_entity", "time_series"])
def native_case(db_session, project, monkeypatch, tmp_path, request):
    backend = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage", lambda: backend
    )
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Native observations",
        columns=_columns(
            "record_id", "account_id", "account_name", "region", "tier", "observed_at", "active"
        ),
        pk_columns=["record_id"],
        row_count=0,
    )
    mapping = _mapping(db_session, table, property_provenance_mode="row")
    mapping.mapping_config = {**mapping.mapping_config, "row_filter": {"active": True}}
    if request.param == "time_series":
        mapping.mapping_config = {
            **mapping.mapping_config,
            "aggregation": "time_series",
            "property_mappings": [
                p for p in mapping.mapping_config["property_mappings"] if p["column"] != "tier"
            ],
            "time_series_properties": [
                {
                    "property": "score",
                    "timestamp_column": "observed_at",
                    "value_column": "tier",
                    "value_type": "number",
                    "shadow": "latest",
                }
            ],
        }
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    db_session.add(mapping)
    db_session.commit()

    def commit(kind, rows):
        function = {"snapshot": commit_snapshot, "append": commit_append, "upsert": commit_upsert}[
            kind
        ]
        result = function(
            db_session,
            datatable_id=table.id,
            df=pd.DataFrame(rows),
            schema_snapshot=table.columns,
            idempotency_key=str(uuid.uuid4()),
            committed_by=None,
            downstream_policy="manual",
            **({"key_columns": ["record_id"]} if kind == "upsert" else {}),
        )
        db_session.commit()
        db_session.refresh(table)
        return result

    def run(force=False, checkpoint=None):
        return _run(db_session, mapping, table, project, force=force, checkpoint=checkpoint)

    return commit, run, mapping, table


def test_direct_updates_identity_change_filter_tombstone_and_history(
    native_case, db_session, project
):
    commit, run, mapping, table = native_case
    commit("snapshot", [_row("r1", "A"), _row("r2", "B"), _row("inactive", "A", active=False)])
    baseline = run()
    assert baseline.execution_options["identity_certificate"]["unique_matching_identities"] is True
    # Two source upserts before one materialization: intermediate insert must disappear.
    commit("upsert", [_row("r1", "A", region="EU")])
    commit("upsert", [_row("r1", "C", region="APAC")])
    direct = run()
    plan = direct.execution_options["input_delta"]
    assert plan["selection_mode"] == "direct_identities"
    assert plan["selected_source_rows"] == 1
    assert plan["decoded_snapshot_rows"] == plan["downloaded_snapshot_bytes"] == 0
    assert plan["schema_acquisition_bytes"] > 0
    assert plan["downloaded_bytes"] >= plan["schema_acquisition_bytes"]
    actual = _facts(db_session, project.id)
    assert set(actual) == {"B", "C"}
    run(force=True)
    assert _facts(db_session, project.id) == actual
    commit("upsert", [_row("r1", "C", active=False)])
    deleted = run()
    assert deleted.execution_options["input_delta"]["selection_mode"] == "direct_identities"
    assert deleted.execution_options["input_delta"]["selected_source_rows"] == 0
    assert set(_facts(db_session, project.id)) == {"B"}
    # Activating another record for existing B retains its original history.
    commit("append", [_row("history", "B", region="EU")])
    history = run()
    assert history.execution_options["input_delta"]["selection_mode"] == "indexed_identities"
    assert history.execution_options["input_delta"]["selected_source_rows"] == 2
    assert history.execution_options["identity_certificate"]["unique_matching_identities"] is False


@pytest.mark.parametrize("duplicate", [True, False])
def test_uncertified_or_duplicate_baseline_never_uses_direct_delta(
    native_case, db_session, duplicate
):
    commit, run, mapping, table = native_case
    rows = [_row("r1", "A"), _row("r2", "A" if duplicate else "B")]
    commit("snapshot", rows)
    baseline = run()
    assert (
        baseline.execution_options["identity_certificate"]["unique_matching_identities"]
        is not duplicate
    )
    if not duplicate:
        baseline.execution_options = {
            k: v for k, v in baseline.execution_options.items() if k != "identity_certificate"
        }
        db_session.add(baseline)
        db_session.commit()
    commit("upsert", [_row("r1", "A", region="EU")])
    changed = run()
    assert changed.execution_options["input_delta"]["selection_mode"] == "indexed_identities"


def test_active_collision_and_replacement_require_complete_history(
    native_case, db_session, project
):
    commit, run, mapping, table = native_case
    commit("snapshot", [_row("r1", "A"), _row("r2", "B"), _row("hidden", "B", active=False)])
    run()
    commit("upsert", [_row("hidden", "B", region="EU")])
    collision = run()
    assert collision.execution_options["input_delta"]["selection_mode"] == "indexed_identities"
    assert collision.execution_options["input_delta"]["selected_source_rows"] == 2
    actual = _facts(db_session, project.id)
    run(force=True)
    assert _facts(db_session, project.id) == actual
    commit("snapshot", [_row("r1", "A", region="EU")])
    replacement = run()
    assert replacement.execution_options["input_delta"]["selection_mode"] == "full"
    assert (
        replacement.execution_options["identity_certificate"]["unique_matching_identities"] is True
    )


def test_sparse_update_over_thousand_rows_never_opens_snapshot(native_case, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization import input_plan

    commit, run, mapping, table = native_case
    commit("snapshot", [_row(f"r{i}", f"A{i}") for i in range(1000)])
    run()
    commit("upsert", [_row("r500", "A500", region="EU")])

    def forbidden_snapshot(*args, **kwargs):
        raise AssertionError("certified sparse update opened full snapshot")

    monkeypatch.setattr(input_plan, "open_row_stream", forbidden_snapshot)
    updated = run()
    plan = updated.execution_options["input_delta"]
    assert plan["selection_mode"] == "direct_identities"
    assert plan["selected_source_rows"] == 1
    assert plan["decoded_snapshot_rows"] == plan["downloaded_snapshot_bytes"] == 0


def test_direct_retry_keeps_certified_selection_after_committed_identity_change(
    native_case, db_session, project, monkeypatch
):
    from sqlmodel import select

    from backend.models.tables.tabular_ontology import (
        TabularMaterializationRunCursor,
        TabularOntologyMaterializationRun,
    )
    from backend.modules.ontology import tabular_mapping
    from backend.modules.ontology.tabular_mapping.materialization import core

    commit, run, mapping, table = native_case
    commit("snapshot", [_row("r1", "A"), _row("r2", "B"), _row("r3", "untouched")])
    baseline = run(checkpoint=db_session.commit)
    assert baseline.execution_options["identity_certificate"]["unique_matching_identities"] is True
    commit("upsert", [_row("r1", "C"), _row("r2", "D")])
    monkeypatch.setattr(core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)
    committed = False
    run_id = None

    class Interrupted(RuntimeError):
        pass

    def checkpoint():
        nonlocal committed, run_id
        current = db_session.exec(
            select(TabularOntologyMaterializationRun).where(
                TabularOntologyMaterializationRun.mapping_id == mapping.id,
                TabularOntologyMaterializationRun.status == "running",
            )
        ).one()
        run_id = current.id
        cursor = db_session.get(TabularMaterializationRunCursor, run_id)
        if cursor is not None and cursor.rows_committed:
            if committed:
                raise Interrupted("after durable direct batch")
            committed = True
        db_session.commit()

    with pytest.raises(Interrupted):
        run(checkpoint=checkpoint)
    db_session.rollback()
    current = db_session.get(TabularOntologyMaterializationRun, run_id)
    db_session.refresh(current)
    assert current.execution_options["input_delta"]["selection_mode"] == "direct_identities"
    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        existing_run=current,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()
    assert completed.status == "completed"
    assert completed.execution_options["input_delta"]["selection_mode"] == "direct_identities"
    assert completed.execution_options["identity_certificate"]["unique_matching_identities"] is True
    assert set(_facts(db_session, project.id)) == {"C", "D", "untouched"}
