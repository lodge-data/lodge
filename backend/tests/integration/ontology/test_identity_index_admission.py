"""Locator admission failures retain the complete materialization fallback."""
# ruff: noqa: F811

from sqlalchemy import text

from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401
from backend.tests.integration.tabular.test_tabular_materialization_incremental_lifecycle import (
    _facts,
)


def test_missing_coverage_uses_explicit_snapshot_fallback(native_case, db_session, project):
    commit, run, mapping, table = native_case
    commit("snapshot", [_row("one", "A"), _row("two", "A")])
    run()
    db_session.execute(text("DELETE FROM data_table_identity_file_indexes"))
    db_session.commit()
    commit("append", [_row("three", "A")])
    result = run()
    plan = result.execution_options["input_delta"]
    assert plan["selection_mode"] == "affected_identities"
    assert plan["decoded_snapshot_rows"] == 3
    actual = _facts(db_session, project.id)
    run(force=True)
    assert _facts(db_session, project.id) == actual


def test_capacity_does_not_reject_valid_materialization(
    native_case, db_session, project, monkeypatch
):
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_identity_index_max_bytes", 0)
    commit, run, mapping, table = native_case
    commit("snapshot", [_row("one", "A"), _row("two", "A")])
    result = run()
    assert result.status == "completed"
    assert (
        db_session.execute(
            text("SELECT count(*) FROM data_table_identity_file_indexes")
        ).scalar_one()
        == 0
    )
    commit("append", [_row("three", "A")])
    result = run()
    assert result.status == "completed"
    assert result.execution_options["input_delta"]["selection_mode"] == "affected_identities"
    actual = _facts(db_session, project.id)
    run(force=True)
    assert _facts(db_session, project.id) == actual


def test_incomplete_coverage_never_authorizes_selection(native_case, db_session):
    commit, run, mapping, table = native_case
    commit("snapshot", [_row("one", "A"), _row("two", "A")])
    run()
    # A header surviving an interrupted external transaction is never a certificate.
    db_session.execute(text("UPDATE data_table_identity_file_indexes SET complete=false"))
    db_session.commit()
    commit("append", [_row("three", "A")])
    result = run()
    assert result.execution_options["input_delta"]["selection_mode"] == "affected_identities"


def test_invalid_physical_identity_cannot_certify_a_clean_delta_baseline(native_case, db_session):
    import pytest

    commit, run, mapping, table = native_case
    commit("snapshot", [_row("bad", None), _row("good", "A")])
    with pytest.raises(AssertionError):
        run()
    header = db_session.execute(
        text("SELECT complete,invalid_rows,indexed_rows FROM data_table_identity_file_indexes")
    ).one()
    assert header == (True, 1, 1)
    commit("append", [_row("second", "A")])
    with pytest.raises(AssertionError):
        run()
    plan = db_session.execute(
        text(
            "SELECT execution_options->'input_delta' FROM tabular_ontology_materialization_runs "
            "ORDER BY created_at DESC LIMIT 1"
        )
    ).scalar_one()
    assert plan["selection_mode"] == "full"
    assert plan["reason"] == "no_certified_baseline"


def test_non_native_source_never_reserves_locator_storage(native_case, db_session, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from backend.modules.ontology.tabular_mapping.materialization import (
        identity_file_index,
        input_plan,
    )

    _, _, mapping, table = native_case
    table.storage_format = "iceberg"
    stream = SimpleNamespace(set_physical_batch_observer=None)

    @contextmanager
    def source(*args, **kwargs):
        yield stream

    def forbidden(*args, **kwargs):
        raise AssertionError("unsupported source reserved locator scratch")

    monkeypatch.setattr(input_plan, "open_row_stream", source)
    monkeypatch.setattr(identity_file_index, "IdentityFileIndexBuilder", forbidden)
    with input_plan.open_materialization_input(
        db_session,
        run=SimpleNamespace(execution_options={"force_rebuild": True}, source_transaction_id=None),
        mapping=mapping,
        datatable=table,
        validation=SimpleNamespace(identity_columns=["id"], row_predicates=[]),
        check=lambda: None,
        include_inferred_relationships=False,
    ) as prepared:
        assert prepared.stream is stream
        assert prepared.index_builder is None

    from backend.modules.ontology.tabular_mapping.materialization.indexed_source import (
        collect_indexed_source,
    )

    metrics = {}
    assert not collect_indexed_source(
        db_session,
        table=table,
        transaction_id=None,
        validation=None,
        changes=None,
        selected=None,
        metrics=metrics,
    )
    assert metrics["identity_index_storage_fallback"] == 1


def test_grouped_non_native_append_uses_provider_snapshot_not_empty_native_catalog(
    native_case, db_session, project, monkeypatch
):
    import pyarrow as pa

    from backend.core.tables.iceberg import reader
    from backend.modules.ontology.tabular_mapping.materialization import indexed_source

    commit, run, mapping, table = native_case
    rows = [_row("one", "A"), _row("two", "A"), _row("three", "A")]
    commit("snapshot", rows[:2])
    run()
    commit("append", rows[2:])
    table.storage_format = "iceberg"
    db_session.add(table)
    db_session.commit()
    opened = []

    def provider(**kwargs):
        opened.append(kwargs)
        snapshot = pa.Table.from_pylist(rows)
        if kwargs.get("columns"):
            snapshot = snapshot.select(kwargs["columns"])
        return snapshot.to_reader()

    monkeypatch.setattr(reader, "iceberg_arrow_batch_reader", provider)
    monkeypatch.setattr(indexed_source, "_resolve_active_files", lambda *args: [])
    result = run()
    assert opened
    assert all(item["datatable_id"] == table.id for item in opened)
    assert (
        result.execution_options["input_delta"]["identity_index_fallback"] == "non_native_storage"
    )
    assert result.execution_options["input_delta"]["selection_mode"] == "affected_identities"
    assert result.execution_options["input_delta"]["selected_source_rows"] == 3
    assert set(_facts(db_session, project.id)) == {"A"}
