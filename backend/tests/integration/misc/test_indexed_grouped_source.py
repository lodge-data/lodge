"""Grouped source deltas retain every observation without opening the snapshot."""
# ruff: noqa: F811

import json
from collections import Counter

from sqlalchemy import text
from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401


def _facts(session, project_id):
    """Compare every physical row, including duplicate display names."""
    session.expire_all()
    return Counter(
        (
            entity.canonical_name,
            json.dumps(
                {
                    key: value
                    for key, value in (entity.properties or {}).items()
                    if key != "_tabular"
                },
                sort_keys=True,
                default=str,
            ),
        )
        for entity in session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project_id,
                col(Entity.archived_at).is_(None),
                col(Entity.entity_type) == "account",
            )
        )
    )


def test_grouped_history_reads_only_live_locators_and_never_rewrites_old_index(
    native_case, db_session, project, monkeypatch
):
    from backend.modules.ontology.tabular_mapping.materialization import input_plan

    commit, run, mapping, table = native_case
    commit("snapshot", [_row(f"r{i}", f"A{i // 2}") for i in range(1000)])
    run()
    assert _facts(db_session, project.id).total() == 500
    baseline = db_session.execute(
        text(
            "SELECT coverage_id,position,xmin::text FROM data_table_identity_file_positions "
            "ORDER BY coverage_id,position"
        )
    ).all()
    assert len(baseline) == 1000

    def forbidden(*args, **kwargs):
        raise AssertionError("grouped delta opened the whole source snapshot")

    def index_count():
        return db_session.execute(
            text("SELECT count(*) FROM data_table_identity_file_positions")
        ).scalar_one()

    cases = [
        ("append", _row("old-history", "A0") | {"observed_at": "2025-01-01", "tier": "99"}, 3),
        ("append", _row("new-history", "A0") | {"observed_at": "2027-01-01", "tier": "7"}, 4),
        ("upsert", _row("new-history", "A0", active=False) | {"observed_at": "2027-01-01"}, 3),
        ("upsert", _row("old-history", "A1", region="EU"), 5),
    ]
    for sequence, (kind, row, selected_count) in enumerate(cases, start=1):
        commit(kind, [row])
        with monkeypatch.context() as patch:
            patch.setattr(input_plan, "open_row_stream", forbidden)
            result = run()
        delta = result.execution_options["input_delta"]
        assert delta["selection_mode"] == "indexed_identities"
        assert delta["decoded_snapshot_rows"] == delta["downloaded_snapshot_bytes"] == 0
        assert delta["selected_source_rows"] == selected_count
        assert index_count() == 1000 + sequence
        old = db_session.execute(
            text(
                "SELECT coverage_id,position,xmin::text FROM data_table_identity_file_positions "
                "WHERE coverage_id=:id ORDER BY coverage_id,position"
            ),
            {"id": baseline[0][0]},
        ).all()
        assert old == baseline
        actual = _facts(db_session, project.id)
        run(force=True)
        assert _facts(db_session, project.id) == actual
        assert index_count() == 1000 + sequence


def test_grouped_relationship_history_and_equal_timestamp_ties_match_full(
    native_case, db_session, project, monkeypatch
):
    from backend.modules.ontology.tabular_mapping.materialization import input_plan

    def _edges(session, mapping):
        return session.execute(
            text(
                "SELECT source.canonical_name, target.canonical_name, evidence.contribution_key "
                "FROM ontology_relationship_evidence evidence "
                "JOIN entities source ON source.id=evidence.from_entity_id "
                "JOIN entities target ON target.id=evidence.to_entity_id "
                "WHERE evidence.project_id=:project AND evidence.write_scope=:scope "
                "ORDER BY 1,2,3"
            ),
            {"project": mapping.project_id, "scope": f"tabular_relationship_join:{mapping.id}"},
        ).all()

    from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
        _seed_relationship_type,
    )

    commit, run, mapping, table = native_case
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    _seed_relationship_type(
        db_session,
        project,
        name="relates_account",
        from_entity_type="account",
        to_entity_type="account",
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "relates_account",
                "source_columns": ["region"],
                "target_mapping_id": str(mapping.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    commit(
        "snapshot",
        [
            _row("a1", "A", region="B"),
            _row("a2", "A", region="C"),
            _row("b", "B", region="C"),
            _row("c", "C", region="B"),
        ],
    )
    run()
    assert _edges(db_session, mapping)
    for kind, row in [
        ("append", _row("a3", "A", region="B") | {"tier": "9"}),
        ("upsert", _row("a2", "A", region="C", active=False)),
        ("upsert", _row("a1", "A", region="C")),
    ]:
        commit(kind, [row])
        with monkeypatch.context() as patch:

            def forbidden(*args, **kwargs):
                raise AssertionError("indexed relationships opened source snapshot")

            patch.setattr(input_plan, "open_row_stream", forbidden)
            result = run()
        assert result.execution_options["input_delta"]["selection_mode"] == "indexed_identities"
        facts, edges = _facts(db_session, project.id), _edges(db_session, mapping)
        run(force=True)
        assert _facts(db_session, project.id) == facts, (kind, row)
        assert _edges(db_session, mapping) == edges


def test_fully_deleted_unindexed_file_does_not_force_permanent_snapshot_scans(
    native_case, db_session, project, monkeypatch
):
    from backend.modules.ontology.tabular_mapping.materialization import input_plan

    commit, run, mapping, table = native_case
    commit("snapshot", [_row("one", "A"), _row("two", "A")])
    old_file = db_session.execute(
        text("SELECT id FROM data_table_files WHERE datatable_id=:table AND content='data'"),
        {"table": table.id},
    ).scalar_one()
    commit("upsert", [_row("one", "A", region="EU"), _row("two", "A", region="EU")])
    run()
    assert (
        db_session.execute(
            text("SELECT count(*) FROM data_table_identity_file_indexes WHERE file_id=:file"),
            {"file": old_file},
        ).scalar_one()
        == 0
    )
    commit("append", [_row("three", "A")])
    with monkeypatch.context() as patch:

        def forbidden(*args, **kwargs):
            raise AssertionError("fully deleted legacy file forced snapshot")

        patch.setattr(input_plan, "open_row_stream", forbidden)
        result = run()
    assert result.execution_options["input_delta"]["selection_mode"] == "indexed_identities"
    assert result.execution_options["input_delta"]["selected_source_rows"] == 3
    assert (
        result.execution_options["stage_timings"]["source"]["identity_index_fully_deleted_files"]
        == 1
    )
    facts = _facts(db_session, project.id)
    run(force=True)
    assert _facts(db_session, project.id) == facts


def test_unaffected_files_do_not_open_parquet_for_indexed_selection(
    native_case, db_session, monkeypatch
):
    from backend.core.tables.transactions.change_rows import ChangeRows

    commit, run, mapping, table = native_case
    commit("snapshot", [_row("a1", "A"), _row("a2", "A")])
    first_key = db_session.execute(
        text(
            "SELECT parquet_object_key FROM data_table_files "
            "WHERE datatable_id=:table AND content='data'"
        ),
        {"table": table.id},
    ).scalar_one()
    commit("append", [_row("b1", "B"), _row("b2", "B")])
    run()
    commit("append", [_row("a3", "A")])
    last_key = db_session.execute(
        text(
            "SELECT parquet_object_key FROM data_table_files "
            "WHERE begin_transaction_id=:tx AND content='data'"
        ),
        {"tx": table.live_transaction_id},
    ).scalar_one()
    opened = []
    original = ChangeRows.read_positions

    def record(self, key, positions):
        opened.append(key)
        yield from original(self, key, positions)

    monkeypatch.setattr(ChangeRows, "read_positions", record)
    from sqlalchemy import event

    lookups = []

    def query(connection, cursor, statement, parameters, context, executemany):
        if "FROM data_table_identity_file_positions" in statement and "row_key IN" in statement:
            lookups.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", query)
    try:
        result = run()
    finally:
        event.remove(connection, "before_cursor_execute", query)
    assert len(lookups) == 1
    assert result.execution_options["input_delta"]["selection_mode"] == "indexed_identities"
    assert opened == [first_key, last_key]
