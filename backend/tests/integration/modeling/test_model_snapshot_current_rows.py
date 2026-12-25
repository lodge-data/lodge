"""Later rules follow original authenticated rows without following later appends."""

import uuid

import pandas as pd
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.transactions import commit_snapshot
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling.snapshot_access import capture_version, require_run, require_version
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.table_row_access import (
    apply_table_row_rule,
    row_signer,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_model_snapshot_access import model_case
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)

pytestmark = pytest.mark.integration


def _later_floor(world):
    key = uuid.uuid4()
    with Session(world.owner_engine) as owner:
        owner.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:tenant,:project,:dimension,'later-model','Later model row')"
            ),
            {
                "id": key,
                "tenant": world.f.tenant,
                "project": world.f.project,
                "dimension": world.f.dimension,
            },
        )
        required = AccessRequirements(
            frozenset({ScopeRequirement(world.f.dimension, frozenset({key}))})
        )
        floor = intern_requirements(owner, world.f.project, required)
        owner.commit()
    return key, floor


@pytest.mark.parametrize(
    "population,operation",
    [
        ("original", "read"),
        ("appended", "read"),
        ("ambiguous", "read"),
        ("original", "export"),
    ],
)
@pytest.mark.parametrize("identity", ["id", "content"])
def test_new_row_requirements_follow_only_original_model_inputs(
    world, monkeypatch, population, identity, operation
):
    w = world
    w.grant(w.f.first, w.f.second)
    rule = None
    with system(monkeypatch), Session(w.owner_engine) as owner:
        if identity == "id":
            rule = save_rule(owner, w, key="first", name="Authenticated initial model input")
            apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
            complete_rule(owner, rule)
        else:
            table = owner.get(DataTable, w.table_id)
            signer = row_signer(owner, w.f.project, table.id)
            rows = read_datatable_arrow(owner, table).to_pylist()
            for row in rows:
                source = signer.sources(row)
                row[INTERNAL_ROW_ID_COLUMN] = None
                row[ROW_PROVENANCE_COLUMN] = signer.stamp(row, source)
            schema = [*table.columns, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}]
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame(rows),
                schema_snapshot=schema,
                idempotency_key="authenticated-no-row-ids",
            )
            owner.commit()
    with model_case(w, monkeypatch, run_kind="train") as case:
        with w.as_viewer() as reader:
            with open_governed_table_selection(
                reader.session, reader.table, case.user, operation="read", complete=True
            ) as selected:
                rows = [row for batch in selected for row in batch.source_rows.to_pylist()]
            assert rows
        key, floor = _later_floor(w)
        with system(monkeypatch), Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            signer = row_signer(owner, w.f.project, table.id)
            sources = [signer.sources(row) for row in rows]
            if population == "original":
                sources[0].setdefault(operation, {})["direct:" + str(key)] = str(floor)
            elif population == "ambiguous":
                rows.append(dict(rows[0]))
                sources.append({"read": {"direct:" + str(key): str(floor)}})
            else:
                rows.append(
                    {
                        "id": 100,
                        "score": 100,
                        "name": "Later private row",
                        INTERNAL_ROW_ID_COLUMN: str(uuid.uuid4()),
                    }
                )
                sources.append({"read": {"direct:" + str(key): str(floor)}})
            for row, source in zip(rows, sources, strict=True):
                row[ROW_PROVENANCE_COLUMN] = signer.stamp(row, source)
                row["__lodge_access_tuple"] = owner.scalar(
                    text("SELECT lodge_combine_access_tuples(:p,CAST(:ids AS uuid[]))"),
                    {"p": w.f.project, "ids": list(source.get("read", {}).values())},
                )
                if row["__lodge_access_tuple"] is not None:
                    row["__lodge_access_tuple"] = str(row["__lodge_access_tuple"])
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame(rows),
                schema_snapshot=table.columns,
                idempotency_key="current-classification",
            )
            owner.commit()
            if rule is not None:
                apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
                complete_rule(owner, rule)
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            if population == "ambiguous":
                with pytest.raises(HTTPException) as denied:
                    require_run(reader.session, run)
                assert denied.value.status_code == 409
                assert denied.value.detail["code"] == "model_input_identity_unavailable"
                return
            if population == "original":
                if operation == "export":
                    read_proof = require_run(reader.session, run)
                    assert str(floor) in read_proof["export_tuples"]
                    assert str(floor) not in read_proof["read_tuples"]
                with pytest.raises(HTTPException) as denied:
                    require_run(reader.session, run, operation=operation)
                assert denied.value.status_code == 403
                assert denied.value.detail["code"] == "model_inputs_restricted"
            else:
                assert str(floor) not in require_run(reader.session, run)["read_tuples"]
        w.grant(w.f.first, w.f.second, key)
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            proof = require_run(reader.session, run)
            assert (str(floor) in proof[operation + "_tuples"]) is (population == "original")
            if population == "original":
                version = ModelVersion(
                    model_id=case.model,
                    project_id=w.f.project,
                    tenant_id=w.f.tenant,
                    version=1,
                    state="candidate",
                    runtime_kind="approved_custom",
                    source_kind="training_run",
                    training_run_id=run.id,
                    artifact_key="bundle",
                    artifact_sha256="a" * 64,
                    artifact_size_bytes=1,
                    manifest_key="manifest",
                    manifest_sha256="b" * 64,
                    environment_lock_key="environment",
                    environment_lock_sha256="c" * 64,
                    input_schema={},
                    output_schema={},
                    metrics_summary={},
                    training_summary={},
                    created_by=run.requested_by,
                )
                reader.session.add(version)
                reader.session.flush()
                capture_version(reader.session, version)
                reader.session.commit()
                identity = version.id
        if population == "original":
            w.grant(w.f.first, w.f.second)
            with w.as_viewer() as reader:
                with pytest.raises(HTTPException) as denied:
                    require_version(
                        reader.session,
                        reader.session.get(ModelVersion, identity),
                        operation=operation,
                    )
                assert denied.value.status_code == 403
                if operation == "export":
                    require_version(reader.session, reader.session.get(ModelVersion, identity))


def test_unchanged_captured_head_does_not_rescan_rows(world, monkeypatch):
    from backend.modules.modeling import snapshot_inputs

    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:

        def refused_scan(*args, **kwargs):
            pytest.fail("An unchanged captured immutable head must not be rehydrated")

        monkeypatch.setattr(snapshot_inputs, "scan_input_binding", refused_scan)
        monkeypatch.setattr(snapshot_inputs, "open_governed_table_selection", refused_scan)
        with w.as_viewer() as reader:
            assert require_run(reader.session, reader.session.get(ModelRun, case.run))["captured"]


def test_unsigned_historical_rows_cannot_be_recertified_from_current_rules(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch) as case:
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame({"id": [100], "score": [100], "name": ["New head"]}),
                schema_snapshot=table.columns,
                idempotency_key="unsigned-current-head",
            )
            owner.commit()
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as refused:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert refused.value.status_code == 409
            assert refused.value.detail["code"] == "model_input_evidence_missing"


def _reissue_rows(w, monkeypatch, case, change):
    """Re-ingest the model's input with new row IDs and a later requirement on one row."""
    with w.as_viewer() as reader:
        with open_governed_table_selection(
            reader.session, reader.table, case.user, operation="read", complete=True
        ) as selected:
            rows = [row for batch in selected for row in batch.source_rows.to_pylist()]
    assert rows and all(row[INTERNAL_ROW_ID_COLUMN] for row in rows)
    key, floor = _later_floor(w)
    with system(monkeypatch), Session(w.owner_engine) as owner:
        table = owner.get(DataTable, w.table_id)
        signer = row_signer(owner, w.f.project, table.id)
        sources = [signer.sources(row) for row in rows]
        sources[0].setdefault("read", {})["direct:" + str(key)] = str(floor)
        if change == "edited":
            rows[0]["score"] = rows[0]["score"] + 1
        for row, source in zip(rows, sources, strict=True):
            row[INTERNAL_ROW_ID_COLUMN] = str(uuid.uuid4())
            row[ROW_PROVENANCE_COLUMN] = signer.stamp(row, source)
            tuple_id = owner.scalar(
                text("SELECT lodge_combine_access_tuples(:p,CAST(:ids AS uuid[]))"),
                {"p": w.f.project, "ids": list(source.get("read", {}).values())},
            )
            row["__lodge_access_tuple"] = None if tuple_id is None else str(tuple_id)
        commit_snapshot(
            owner,
            datatable_id=table.id,
            df=pd.DataFrame(rows),
            schema_snapshot=table.columns,
            idempotency_key="reissued-row-ids",
        )
        owner.commit()
    return key, floor


def _identified_run(w, monkeypatch):
    w.grant(w.f.first, w.f.second)
    with system(monkeypatch), Session(w.owner_engine) as owner:
        rule = save_rule(owner, w, key="first", name="Authenticated reissued model input")
        apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
        complete_rule(owner, rule)
    return rule


def _reapply(w, monkeypatch, rule):
    with system(monkeypatch), Session(w.owner_engine) as owner:
        apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
        complete_rule(owner, rule)


@pytest.mark.parametrize("change", ["reissued", "edited"])
def test_reissued_row_ids_match_original_rows_by_unchanged_content(world, monkeypatch, change):
    """A re-ingest that only reissues row IDs keeps the run readable under current rules."""
    w = world
    rule = _identified_run(w, monkeypatch)
    with model_case(w, monkeypatch, run_kind="train") as case:
        key, floor = _reissue_rows(w, monkeypatch, case, change)
        _reapply(w, monkeypatch, rule)
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            with pytest.raises(HTTPException) as refused:
                require_run(reader.session, run)
            if change == "edited":
                # An edited original row has no current copy; it still fails closed.
                assert refused.value.status_code == 409
                assert refused.value.detail["code"] == "model_input_identity_unavailable"
                return
            # The reissued copy's later requirement now governs the original row.
            assert refused.value.status_code == 403
        w.grant(w.f.first, w.f.second, key)
        with w.as_viewer() as reader:
            proof = require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert str(floor) in proof["read_tuples"]


def _stored_evidence(w) -> int:
    with Session(w.owner_engine) as owner:
        return owner.scalar(text("SELECT count(*) FROM lodge_private.model_input_evidence"))


def _refuse_scans(monkeypatch):
    from backend.modules.modeling import snapshot_inputs

    def refused(*args, **kwargs):
        pytest.fail("Stored input evidence must be reused instead of rescanning rows")

    monkeypatch.setattr(snapshot_inputs, "scan_input_binding", refused)


@pytest.mark.parametrize("change", ["reissued", "edited"])
def test_stored_input_evidence_is_reused_and_every_reader_is_still_checked(
    world, monkeypatch, change
):
    w = world
    rule = _identified_run(w, monkeypatch)
    with model_case(w, monkeypatch, run_kind="train") as case:
        key, floor = _reissue_rows(w, monkeypatch, case, change)
        _reapply(w, monkeypatch, rule)
        before = _stored_evidence(w)
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as first:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
        assert _stored_evidence(w) == before + 1
        _refuse_scans(monkeypatch)
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as again:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
        assert again.value.status_code == first.value.status_code
        assert again.value.detail == first.value.detail
        if change == "edited":
            assert again.value.detail["code"] == "model_input_identity_unavailable"
            return
        # Without the later key this reader is refused from the stored evidence alone.
        assert again.value.status_code == 403
        w.grant(w.f.first, w.f.second, key)
        with w.as_viewer() as reader:
            proof = require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert str(floor) in proof["read_tuples"]
        w.grant(w.f.first)
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as narrowed:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert narrowed.value.status_code == 403


def test_warm_up_stores_evidence_for_runs_whose_inputs_changed(world, monkeypatch):
    from backend.core.ops.tasks.modeling.input_evidence import (
        run_scheduled_model_input_evidence,
    )
    from backend.modules.modeling.input_evidence import stale_model_runs
    from backend.workers import access_context

    w = world
    rule = _identified_run(w, monkeypatch)
    with model_case(w, monkeypatch, run_kind="train") as case:
        key, floor = _reissue_rows(w, monkeypatch, case, "reissued")
        _reapply(w, monkeypatch, rule)
        w.grant(w.f.first, w.f.second, key)
        monkeypatch.setattr(access_context, "_worker_pid", __import__("os").getpid())
        with system(monkeypatch), Session(w.engine) as session:
            assert [item["run"] for item in stale_model_runs(session, 10)] == [str(case.run)]
            session.rollback()
            run_scheduled_model_input_evidence(session)
            assert stale_model_runs(session, 10) == []
        _refuse_scans(monkeypatch)
        with w.as_viewer() as reader:
            proof = require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert str(floor) in proof["read_tuples"]


def test_input_evidence_commands_refuse_unsigned_and_cross_reader_calls(world, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    from backend.modules.modeling.input_evidence import stale_model_runs

    w = world
    with w.as_viewer() as reader:
        with pytest.raises(DBAPIError):
            reader.session.scalar(
                text("SELECT lodge_model_input_evidence(:p,:s,NULL)"),
                {"p": '{"command":"stale"}', "s": "0" * 64},
            )
        reader.session.rollback()
        with pytest.raises(PermissionError):
            stale_model_runs(reader.session, 10)
