"""Migration reviews restore retained history without admitting new unsigned outputs."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.migrations.model_history_recovery import recover_history
from backend.models.modeling.lifecycle import ModelRun
from backend.modules.modeling.snapshot_access import require_run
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

pytestmark = pytest.mark.integration


def baseline(w, run_id):
    with w.owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE model_runs SET status='succeeded',phase='completed' WHERE id=:id"),
            {"id": run_id},
        )
        connection.execute(
            text(
                "INSERT INTO lodge_private.model_history_recovery(subject_kind,"
                "subject_id,project_id,original_digest,original_created_at,"
                "original_record) SELECT "
                "'run',id,project_id,lodge_private.model_run_digest(id),created_at,"
                "to_jsonb(r) FROM model_runs r WHERE id=:id"
            ),
            {"id": run_id},
        )


def test_review_restores_retained_run_and_revocation_still_hides_it(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
        assert result == {"recovered": 1, "unavailable": 0}
        with w.as_viewer() as reader:
            evidence = require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert evidence["captured"] is True
            assert str(case.run) in {str(value) for value in evidence["reviewed_runs"]}
        w.grant()
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert denied.value.status_code == 403


def test_a_runtime_read_never_certifies_an_unsigned_run_created_after_the_migration(
    world, monkeypatch
):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert denied.value.status_code == 409
            assert denied.value.detail["code"] == "model_access_evidence_missing"


def test_partial_input_access_does_not_create_a_recovery_receipt(world, monkeypatch):
    w = world
    w.grant(w.f.first)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
        assert result == {"recovered": 0, "unavailable": 1}
        with w.owner_engine.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.model_snapshot_receipts WHERE "
                        "subject_kind='run' AND subject_id=:id"
                    ),
                    {"id": case.run},
                )
                == 0
            )
            outcome, failure = connection.execute(
                text(
                    "SELECT outcome,failure FROM lodge_private.model_history_recovery "
                    "WHERE subject_kind='run' AND subject_id=:id"
                ),
                {"id": case.run},
            ).one()
            assert outcome == "unavailable"
            assert failure


def test_changed_originals_cannot_reuse_a_migration_baseline(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        with w.owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE model_runs SET input_manifest_sha256=:digest WHERE id=:id"),
                {"id": case.run, "digest": "0" * 64},
            )
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
        assert result == {"recovered": 0, "unavailable": 1}
        with w.owner_engine.connect() as connection:
            assert "changed after" in connection.scalar(
                text(
                    "SELECT failure FROM lodge_private.model_history_recovery WHERE "
                    "subject_kind='run' AND subject_id=:id"
                ),
                {"id": case.run},
            )


def test_recovery_dry_run_has_no_persistent_writes(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None, dry_run=True)
        assert result == {"recovered": 1, "unavailable": 0}
        with Session(w.owner_engine) as session:
            assert (
                session.scalar(
                    text(
                        "SELECT outcome FROM lodge_private.model_history_recovery WHERE "
                        "subject_kind='run' AND subject_id=:id"
                    ),
                    {"id": case.run},
                )
                == "pending"
            )
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.model_snapshot_receipts WHERE "
                        "subject_id=:id"
                    ),
                    {"id": case.run},
                )
                == 0
            )


def test_reviewed_legacy_floor_requires_complete_current_project_access(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        # Emulate a preserved baseline from before the project's restrictions existed.
        with w.owner_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE lodge_private.model_history_recovery SET "
                    "unrestricted_at_migration=true WHERE subject_id=:id"
                ),
                {"id": case.run},
            )
        with w.as_viewer() as reader:
            floor = reader.session.scalar(
                text("SELECT lodge_model_history_review_floor(:id)"), {"id": case.run}
            )
            assert {str(w.first), str(w.second)} <= set(map(str, floor))
        w.grant(w.f.first)
        with w.as_viewer() as reader:
            assert (
                reader.session.scalar(
                    text("SELECT lodge_model_history_review_floor(:id)"), {"id": case.run}
                )
                is None
            )


def test_review_preserves_exact_legacy_inputs_after_the_table_head_changes(world, monkeypatch):
    import pandas as pd

    from backend.core.tables.transactions import commit_snapshot
    from backend.models.tables.data_tables import DataTable

    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        with w.owner_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE lodge_private.model_history_recovery "
                    "SET unrestricted_at_migration=true WHERE subject_id=:id"
                ),
                {"id": case.run},
            )
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame({"id": [100], "score": [100], "name": ["New head"]}),
                schema_snapshot=table.columns,
                idempotency_key="review-current-head",
            )
            owner.commit()
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
        assert result == {"recovered": 1, "unavailable": 0}

        def unexpected_scan(*args, **kwargs):
            pytest.fail("Reviewed history must not rescan immutable input files on a read")

        monkeypatch.setattr(
            "backend.modules.modeling.snapshot_inputs.scan_input_binding", unexpected_scan
        )
        monkeypatch.setattr(
            "backend.modules.modeling.snapshot_inputs.open_governed_table_selection",
            unexpected_scan,
        )
        with w.as_viewer() as reader:
            assert require_run(reader.session, reader.session.get(ModelRun, case.run))["captured"]
        w.grant(w.f.first)
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_run(reader.session, reader.session.get(ModelRun, case.run))
            assert denied.value.status_code == 403


@pytest.mark.parametrize("tampered", [False, True])
def test_legacy_managed_sources_require_both_retained_hashes(world, monkeypatch, tampered):
    import hashlib
    import json

    from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
    from backend.modules.modeling.snapshot_access import require_version

    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        manifest = {"files": [{"path": "model.bin", "sha256": "a" * 64, "size_bytes": 1}]}
        environment = {"python": "3.12"}

        def digest(value):
            return hashlib.sha256(
                json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()

        with Session(w.owner_engine) as owner:
            model = owner.get(ModelAsset, case.model)
            model.training_spec = {
                "kind": "lodge_managed_import",
                "manifest": manifest,
                "environment_lock": environment,
            }
            owner.add(model)
            version = ModelVersion(
                model_id=case.model,
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                version=1,
                state="approved",
                runtime_kind="approved_custom",
                source_kind="managed_import",
                artifact_key="packages/model.bin",
                artifact_sha256="a" * 64,
                artifact_size_bytes=1,
                manifest_key="packages/manifest.json",
                manifest_sha256=digest(manifest),
                environment_lock_key="packages/environment.json",
                environment_lock_sha256="0" * 64 if tampered else digest(environment),
                input_schema={},
                output_schema={},
                metrics_summary={},
                training_summary={},
                created_by=uuid.UUID(w.f.principal.principal_id),
            )
            owner.add(version)
            owner.commit()
            identity = version.id
            owner.execute(
                text(
                    "INSERT INTO lodge_private.model_history_recovery(subject_kind,subject_id,"
                    "project_id,original_digest,original_created_at,original_record) "
                    "SELECT 'version',id,project_id,lodge_private.model_version_digest(id),"
                    "created_at,to_jsonb(v) FROM model_versions v WHERE id=:id"
                ),
                {"id": identity},
            )
            owner.commit()
        try:
            result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
            assert result == (
                {"recovered": 0, "unavailable": 1}
                if tampered
                else {"recovered": 1, "unavailable": 0}
            )
            if not tampered:
                with w.as_viewer() as reader:
                    assert require_version(
                        reader.session, reader.session.get(ModelVersion, identity)
                    )["captured"]
        finally:
            with w.owner_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM model_versions WHERE id=:id"), {"id": identity}
                )


def test_standard_tabular_training_bindings_keep_their_implicit_kind(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(
        w,
        monkeypatch,
        register=False,
        prepare=False,
        run_kind="train",
        task_type="classification",
        input_role="train",
        target_column="score",
    ) as case:
        with Session(w.owner_engine) as owner:
            run = owner.get(ModelRun, case.run)
            run.input_bindings = [
                {key: value for key, value in binding.items() if key != "kind"}
                for binding in run.input_bindings
            ]
            owner.add(run)
            owner.commit()
        baseline(w, case.run)
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
        assert result == {"recovered": 1, "unavailable": 0}
        with w.as_viewer() as reader:
            assert require_run(reader.session, reader.session.get(ModelRun, case.run))["captured"]


@pytest.mark.parametrize("before_rules", [False, True])
def test_dated_project_scope_review_preserves_a_retained_schema(world, monkeypatch, before_rules):
    from datetime import timedelta

    import pandas as pd

    from backend.core.tables.transactions import commit_snapshot
    from backend.migrations.history_scope_review import review_original_model_scopes
    from backend.models.tables.data_tables import DataTable

    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        if before_rules:
            with Session(w.owner_engine) as owner:
                run = owner.get(ModelRun, case.run)
                run.created_at -= timedelta(hours=1)
                owner.add(run)
                owner.commit()
        baseline(w, case.run)
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame({"id": [100], "new_field": ["New schema"]}),
                schema_snapshot=[
                    {"name": "id", "type": "BIGINT"},
                    {"name": "new_field", "type": "TEXT"},
                ],
                idempotency_key="review-retained-schema",
            )
            owner.commit()
        review_original_model_scopes()
        result = recover_history(w.owner_engine, w.engine, report=lambda _: None)
        assert result == (
            {"recovered": 1, "unavailable": 0}
            if before_rules
            else {"recovered": 0, "unavailable": 1}
        )
        if before_rules:
            with w.as_viewer() as reader:
                assert require_run(reader.session, reader.session.get(ModelRun, case.run))[
                    "captured"
                ]
            w.grant(w.f.first)
            with w.as_viewer() as reader:
                with pytest.raises(HTTPException) as denied:
                    require_run(reader.session, reader.session.get(ModelRun, case.run))
                assert denied.value.status_code == 403


def test_warm_up_caches_reviewed_history_for_its_readers(world, monkeypatch):
    """A reviewed run is warmed under its own receipt and then read without a rescan."""
    import os

    import pandas as pd

    from backend.core.ops.tasks.modeling.input_evidence import (
        run_scheduled_model_input_evidence,
    )
    from backend.core.tables.transactions import commit_snapshot
    from backend.models.tables.data_tables import DataTable
    from backend.modules.modeling.input_evidence import stale_model_runs
    from backend.tests.integration.tabular.test_table_row_rule_backfill import system
    from backend.workers import access_context

    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, register=False, prepare=False) as case:
        baseline(w, case.run)
        assert recover_history(w.owner_engine, w.engine, report=lambda _: None) == {
            "recovered": 1,
            "unavailable": 0,
        }
        with w.as_viewer() as reader:
            expected = require_run(reader.session, reader.session.get(ModelRun, case.run))
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame({"id": [100], "score": [100], "name": ["New head"]}),
                schema_snapshot=table.columns,
                idempotency_key="reviewed-warm-head",
            )
            owner.commit()
        with Session(w.owner_engine) as owner:
            before = owner.scalar(
                text("SELECT max(computed_at) FROM lodge_private.model_input_evidence")
            )
        monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
        with system(monkeypatch), Session(w.engine) as session:
            assert [item["run"] for item in stale_model_runs(session, 10)] == [str(case.run)]
            session.rollback()
            run_scheduled_model_input_evidence(session)
            assert stale_model_runs(session, 10) == []
        with Session(w.owner_engine) as owner:
            stored = (
                owner.execute(
                    text(
                        "SELECT matched FROM lodge_private.model_input_evidence "
                        "WHERE :before IS NULL OR computed_at > :before"
                    ),
                    {"before": before},
                )
                .scalars()
                .all()
            )
        assert len(stored) == 1

        def refused(*args, **kwargs):
            pytest.fail("Warmed reviewed history must be read from its stored evidence")

        monkeypatch.setattr("backend.modules.modeling.snapshot_inputs.scan_input_binding", refused)
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            if stored[0]:
                assert require_run(reader.session, run)["captured"] is expected["captured"]
            else:
                # The head replaced every original row: the cached outcome still fails closed.
                with pytest.raises(HTTPException) as refused_read:
                    require_run(reader.session, run)
                assert refused_read.value.detail["code"] == "model_input_identity_unavailable"
