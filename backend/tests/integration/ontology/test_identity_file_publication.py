"""Physical coverage publication is atomic, scoped, and reader-thread safe."""
# ruff: noqa: F811

import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.models.tables.files import DataTableFile
from backend.models.tables.identity_files import DataTableIdentityFileIndex as Coverage
from backend.modules.ontology.tabular_mapping.materialization.identity_file_index import (
    IdentityFileIndexBuilder,
)
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401


@pytest.fixture
def physical(native_case, db_session):
    commit, run, mapping, table = native_case
    rows = [_row("one", "A"), _row("two", "A")]
    commit("snapshot", rows)
    completed = run()
    file = db_session.exec(
        select(DataTableFile).where(
            DataTableFile.datatable_id == table.id, DataTableFile.content == "data"
        )
    ).one()
    db_session.execute(text("DELETE FROM data_table_identity_file_indexes"))
    db_session.commit()
    batch = pa.Table.from_pylist(rows)
    validation = SimpleNamespace(identity_columns=["account_id"], allow_blank_identity_values=False)
    return table, completed, file, batch, validation


def builder(db_session, physical, **kwargs):
    table, run, _, _, validation = physical
    return IdentityFileIndexBuilder(
        db_session, table=table, run=run, validation=validation, **kwargs
    )


def count(session):
    return session.execute(
        text("SELECT count(*) FROM data_table_identity_file_positions")
    ).scalar_one()


def test_partial_scan_does_not_publish_and_thread_complete_scan_does(physical, db_session):
    table, run, file, batch, validation = physical
    index = builder(db_session, physical)
    try:
        index.observe(file, 0, batch.slice(0, 1), 2, batch.schema)
        index.publish()
        assert count(db_session) == 0
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(index.observe, file, 1, batch.slice(1), 2, batch.schema).result()
        index.publish()
        assert count(db_session) == 2
        header = db_session.exec(select(Coverage)).one()
        assert header.complete and header.physical_rows == 2
    finally:
        index.close()


def test_cancel_copy_rolls_back_header_and_positions(physical, db_session):
    _, _, file, batch, _ = physical
    calls = 0

    def cancel(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise InterruptedError("cancel publication")

    index = builder(db_session, physical, progress_callback=cancel)
    try:
        index.observe(file, 0, batch, 2, batch.schema)
        with pytest.raises(InterruptedError, match="cancel publication"):
            index.publish()
        db_session.rollback()
        assert count(db_session) == 0
        assert db_session.exec(select(Coverage)).all() == []
    finally:
        index.close()


@pytest.mark.parametrize("tamper", ["object", "table", "project", "tenant", "branch", "count"])
def test_immutable_file_binding_is_revalidated_at_publication(physical, db_session, tamper):
    _, _, file, batch, _ = physical
    index = builder(db_session, physical)
    try:
        index.observe(file, 0, batch, 2, batch.schema)
        # Roll back the adversarial catalog mutation after the rejection.
        field, value = {
            "object": ("parquet_object_key", "another-object"),
            "table": ("datatable_id", uuid.uuid4()),
            "project": ("project_id", uuid.uuid4()),
            "tenant": ("tenant_id", uuid.uuid4()),
            "branch": ("project_branch_id", uuid.uuid4()),
            "count": ("row_count", 3),
        }[tamper]
        # Alter the captured scope for FK-bound substitutions, avoiding invalid fixtures.
        if tamper in {"table", "project", "tenant", "branch"}:
            if tamper == "branch":
                index.source_branch_id = value
            else:
                setattr(
                    index.table,
                    {"table": "id", "tenant": "tenant_id", "project": "project_id"}[tamper],
                    value,
                )
        else:
            setattr(file, field, value)
            db_session.add(file)
            db_session.flush()
        with pytest.raises(ValueError, match="scope or immutable binding"):
            index.publish()
        db_session.rollback()
        assert count(db_session) == 0
    finally:
        index.close()


def test_source_lifetime_cascades_positions_but_run_history_does_not(physical, db_session):
    _, run, file, batch, _ = physical
    index = builder(db_session, physical)
    try:
        index.observe(file, 0, batch, 2, batch.schema)
        index.publish()
        db_session.flush()
        db_session.execute(
            text("DELETE FROM tabular_ontology_materialization_runs WHERE id=:id"), {"id": run.id}
        )
        assert count(db_session) == 2
        assert (
            db_session.execute(
                text("SELECT builder_run_id FROM data_table_identity_file_indexes")
            ).scalar_one()
            is None
        )
        db_session.execute(text("DELETE FROM data_table_files WHERE id=:id"), {"id": file.id})
        assert count(db_session) == 0
        assert (
            db_session.execute(
                text("SELECT count(*) FROM data_table_identity_file_indexes")
            ).scalar_one()
            == 0
        )
    finally:
        index.close()


def test_schema_semantics_and_invalid_physical_positions_are_distinct(physical, db_session):
    _, _, file, _, _ = physical
    index = builder(db_session, physical)
    try:
        for type_, values in [(pa.int64(), [1, None]), (pa.float64(), [1.0, None])]:
            batch = pa.table({"account_id": pa.array(values, type=type_)})
            index.observe(file, 0, batch, 2, batch.schema)
        index.publish()
        headers = db_session.exec(select(Coverage)).all()
        assert len(headers) == 2
        assert len({header.identity_fingerprint for header in headers}) == 2
        assert all(
            header.complete and header.invalid_rows == header.indexed_rows == 1
            for header in headers
        )
        assert count(db_session) == 2
    finally:
        index.close()


def test_inherited_main_file_builds_once_per_branch_and_reuses_main_coverage(
    physical, db_session, project
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    table, _, file, batch, validation = physical
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=f"locator-{i}")
        for i in range(2)
    ]
    db_session.add_all(branches)
    db_session.commit()
    branch_ids = [branch.id for branch in branches]
    for branch_id in branch_ids:
        with selected_branch_scope(branch_id):
            index = IdentityFileIndexBuilder(
                db_session,
                table=table,
                run=SimpleNamespace(id=None, project_branch_id=branch_id),
                validation=validation,
            )
            try:
                index.observe(file, 0, batch, 2, batch.schema)
                index.publish()
                db_session.commit()
                assert index.metrics["identity_index_positions_inserted"] == 2
                index.observe(file, 0, batch, 2, batch.schema)
                index.publish()
                assert index.metrics["identity_index_positions_inserted"] == 2
            finally:
                index.close()
    assert count(db_session) == 4
    # Main has no visibility into branch-local headers and builds its own once.
    index = builder(db_session, physical)
    try:
        index.observe(file, 0, batch, 2, batch.schema)
        index.publish()
        db_session.commit()
    finally:
        index.close()
    assert count(db_session) == 6
    third = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="locator-third")
    db_session.add(third)
    db_session.commit()
    with selected_branch_scope(third.id):
        index = IdentityFileIndexBuilder(
            db_session,
            table=table,
            run=SimpleNamespace(id=None, project_branch_id=third.id),
            validation=validation,
        )
        try:
            index.observe(file, 0, batch, 2, batch.schema)
            index.publish()
            assert index.metrics.get("identity_index_positions_inserted", 0) == 0
        finally:
            index.close()
    assert count(db_session) == 6


def test_busy_namespace_is_nonblocking_and_retry_reuses_certified_rows(
    physical, db_session, engine
):
    from backend.modules.ontology.tabular_mapping.common import _json_hash
    from backend.modules.ontology.tabular_mapping.materialization.identity_file_index import (
        identity_configuration,
    )

    table, _, file, batch, validation = physical
    batch = pa.table({"account_id": pa.array([7, 7], type=pa.int32())})
    first = builder(db_session, physical)
    second = builder(db_session, physical)
    fingerprint = _json_hash(identity_configuration(table.id, validation, batch.schema))
    try:
        for index in [first, second]:
            index.observe(file, 0, batch, 2, batch.schema)
        with engine.connect() as contender:
            contender.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": f"identity-index:{table.id}:None:{fingerprint}"},
            )
            first.publish()
            assert first.metrics["identity_index_busy_fallback"] == 1
            assert count(db_session) == 0
            contender.rollback()
        first.publish()
        assert count(db_session) == 2
        second.publish()
        assert count(db_session) == 2
        assert second.metrics["identity_index_files_reused"] == 1
    finally:
        first.close()
        second.close()


def test_branch_selector_reads_inherited_files_without_other_branch_coverage(
    native_case, db_session, project
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.tables.transactions.changes import open_transaction_changes
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.tabular_mapping.materialization.indexed_source import (
        collect_indexed_source,
    )
    from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
    from backend.modules.ontology.tabular_mapping.materialization.selected_source import (
        SelectedSource,
    )

    commit, run, mapping, table = native_case
    rows = [_row("one", "A"), _row("two", "A")]
    commit("snapshot", rows)
    baseline_tx = table.live_transaction_id
    file = db_session.exec(
        select(DataTableFile).where(
            DataTableFile.datatable_id == table.id, DataTableFile.content == "data"
        )
    ).one()
    commit("append", [_row("three", "A")])
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=f"read-{i}")
        for i in range(2)
    ]
    db_session.add_all(branches)
    db_session.commit()
    branch_ids = [branch.id for branch in branches]
    validation = SimpleNamespace(
        identity_columns=["account_id"],
        allow_blank_identity_values=False,
        row_matches=lambda row: True,
    )
    for index, branch_id in enumerate(branch_ids):
        with (
            selected_branch_scope(branch_id),
            open_transaction_changes(
                db_session,
                datatable=table,
                from_transaction_id=baseline_tx,
                to_transaction_id=table.live_transaction_id,
                columns=None,
                cancellation_check=lambda: None,
            ) as changes,
        ):
            if index == 0:
                builder = IdentityFileIndexBuilder(
                    db_session,
                    table=table,
                    run=SimpleNamespace(id=None, project_branch_id=branch_id),
                    validation=validation,
                )
                try:
                    batch = pa.Table.from_pylist(rows, schema=changes.arrow_schema)
                    builder.observe(file, 0, batch, 2, changes.arrow_schema)
                    for batch in changes.iter_batches():
                        builder.observe_change(batch, changes.arrow_schema)
                    builder.publish()
                    db_session.commit()
                finally:
                    builder.close()
            selected = SelectedSource(check=lambda: None)
            try:
                selected.add_keys(
                    [_safe_row_key(datatable_id=table.id, validation=validation, row=rows[0])]
                )
                indexed = collect_indexed_source(
                    db_session,
                    table=table,
                    transaction_id=table.live_transaction_id,
                    validation=validation,
                    changes=changes,
                    selected=selected,
                    metrics={},
                )
                assert indexed is (index == 0)
                assert selected.count == (3 if index == 0 else 0)
            finally:
                selected.close()
