"""Old-vs-new equivalence for join-table relationship target resolution.

``join_target_reference.reference_join_targets`` is the Python resolver the
DuckDB store replaced; every fixture below runs through both and the per-row
identities (values AND order), the per-match valid windows, and the distinct
target row keys must agree exactly.
"""

from __future__ import annotations

import random
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _json_hash,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    input_plan,
    join_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.join_target_loader import (
    open_join_target_store,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.tests.unit.misc.join_target_reference import random_fixture, reference_join_targets


def _reference_or_error(rel, join_rows, rows):
    try:
        return reference_join_targets(rel, join_rows, rows)
    except MappingValidationError as exc:
        return exc


def _store_for(fixtures: list[dict[str, Any]]) -> JoinTargetStore:
    store = JoinTargetStore({index: fixture["rel"] for index, fixture in enumerate(fixtures)})
    for index, fixture in enumerate(fixtures):
        # Batches of odd sizes so the join-row ordinal must survive batching.
        join_rows = fixture["join_rows"]
        for start in range(0, len(join_rows), 7):
            store.add_join_rows([index], join_rows[start : start + 7])
    rows = fixtures[0]["rows"]
    for row_index, row in enumerate(rows):
        store.add_source_row(row_index, row)
    store.build()
    return store


def _assert_cursor_matches_reference(
    cursor: join_targets.JoinTargetCursor,
    reference: tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, str], tuple[Any, Any]]],
    *,
    access_order: list[int],
) -> None:
    identities_by_row, intervals_by_row = reference
    for row_index in access_order:
        expected = identities_by_row.get(row_index, [])
        records = list(cursor.records(row_index))
        actual = [identity for identity, _target, _interval in records]
        # Hash equality is type-exact where ``==`` is not (0 == 0.0 == False).
        expected_hashes = [_json_hash(identity) for identity in expected]
        assert [_json_hash(identity) for identity in actual] == expected_hashes, (
            row_index,
            actual,
            expected,
        )
        assert [list(identity) for identity in actual] == [list(identity) for identity in expected]
        assert [interval for _identity, _target, interval in records] == [
            intervals_by_row.get((row_index, identity_hash)) for identity_hash in expected_hashes
        ]
    datatable_id = uuid.uuid4()
    expected_row_keys = {
        _row_key(datatable_id, identity)
        for identities in identities_by_row.values()
        for identity in identities
    }
    assert {
        row_key
        for batch in cursor.target_row_key_batches(datatable_id, batch_size=3)
        for row_key in batch
    } == expected_row_keys


@pytest.mark.parametrize("key_width", [1, 2])
@pytest.mark.parametrize("with_interval", [False, True])
@pytest.mark.parametrize("seed", range(12))
def test_duckdb_join_matches_python_reference(
    seed: int, key_width: int, with_interval: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Tiny pages so every fixture crosses page boundaries and rewinds.
    monkeypatch.setattr(join_targets, "SOURCE_ROWS_PER_PAGE", 3)
    fixture = random_fixture(seed, key_width=key_width, with_interval=with_interval)
    rows, join_rows, rel = fixture["rows"], fixture["join_rows"], fixture["rel"]
    reference = _reference_or_error(rel, join_rows, rows)
    if isinstance(reference, MappingValidationError):
        with pytest.raises(MappingValidationError, match=str(reference).split(":")[-1].strip()):
            _store_for([fixture])
        return
    store = _store_for([fixture])
    try:
        cursor = store.cursor(0)
        forward = list(range(len(rows) + 2))
        shuffled = random.Random(seed).sample(forward, len(forward))
        _assert_cursor_matches_reference(cursor, reference, access_order=forward)
        _assert_cursor_matches_reference(cursor, reference, access_order=shuffled)
    finally:
        store.close()


def test_relationships_sharing_one_join_table_resolve_independently() -> None:
    first = random_fixture(101, key_width=1, with_interval=True)
    # A single bound cannot be inverted, so every random join row parses.
    first["rel"].pop("valid_to_column")
    second = random_fixture(202, key_width=1, with_interval=False)
    # Same source rows and same join rows for both relationships, but the
    # second reads different columns of the join table.
    second["rows"] = first["rows"]
    second["join_rows"] = first["join_rows"]
    second["rel"] = dict(
        second["rel"],
        join_source_columns=["jt_id"],
        join_target_columns=["jsrc_0", "jt_code"],
    )
    store = JoinTargetStore({0: first["rel"], 1: second["rel"]})
    for start in range(0, len(first["join_rows"]), 5):
        store.add_join_rows([0, 1], first["join_rows"][start : start + 5])
    for row_index, row in enumerate(first["rows"]):
        store.add_source_row(row_index, row)
    store.build()
    try:
        for rel_index, fixture in enumerate((first, second)):
            reference = reference_join_targets(
                fixture["rel"], fixture["join_rows"], fixture["rows"]
            )
            _assert_cursor_matches_reference(
                store.cursor(rel_index),
                reference,
                access_order=list(range(len(fixture["rows"]))),
            )
    finally:
        store.close()


def test_identical_join_plans_normalize_and_hash_each_physical_row_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = random_fixture(303, key_width=1, with_interval=False)
    second_rel = {**first["rel"], "relationship_type": "second_relation"}
    store = JoinTargetStore({0: first["rel"], 1: second_rel})
    hashes = 0
    original = join_targets._identity_json_and_hash

    def count_hashes(identity):
        nonlocal hashes
        hashes += 1
        return original(identity)

    monkeypatch.setattr(join_targets, "_identity_json_and_hash", count_hashes)
    columns = [
        *first["rel"]["join_source_columns"],
        *first["rel"]["join_target_columns"],
    ]
    rows = [tuple(row.get(column) for column in columns) for row in first["join_rows"]]
    try:
        store.add_join_column_rows([0, 1], columns, rows)
        assert hashes <= len(rows)
    finally:
        store.close()


def test_shared_join_plan_keeps_each_relationships_fixed_dates() -> None:
    """Two entries reading the same join columns may declare different dates."""
    fixture = random_fixture(404, key_width=1, with_interval=False)
    season = {**fixture["rel"], "valid_from_date": "2025-08-01"}
    alumni = {
        **fixture["rel"],
        "relationship_type": "alumni_of",
        "valid_from_date": "2019",
        "valid_to_date": "2024-05-31",
    }
    columns = [*fixture["rel"]["join_source_columns"], *fixture["rel"]["join_target_columns"]]
    rows = [tuple(row.get(column) for column in columns) for row in fixture["join_rows"]]
    store = JoinTargetStore({0: season, 1: alumni})
    store.add_join_column_rows([0, 1], columns, rows)
    for row_index, row in enumerate(fixture["rows"]):
        store.add_source_row(row_index, row)
    store.build()
    try:
        matched = 0
        for rel_index, rel in enumerate((season, alumni)):
            reference = reference_join_targets(rel, fixture["join_rows"], fixture["rows"])
            _assert_cursor_matches_reference(
                store.cursor(rel_index),
                reference,
                access_order=list(range(len(fixture["rows"]))),
            )
            matched += sum(len(identities) for identities in reference[0].values())
        assert matched, "the fixture must match at least one join row"
        utc = timezone.utc
        expected = {
            0: (datetime(2025, 8, 1, tzinfo=utc), None),
            1: (
                datetime(2019, 1, 1, tzinfo=utc),
                datetime(2024, 5, 31, 23, 59, 59, 999999, tzinfo=utc),
            ),
        }
        for rel_index, interval in expected.items():
            cursor = store.cursor(rel_index)
            intervals = {
                record[2]
                for row_index in range(len(fixture["rows"]))
                for record in cursor.records(row_index)
            }
            assert intervals <= {interval}
    finally:
        store.close()


def test_join_table_reader_requests_only_required_columns(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    join_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Narrow links",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
        row_count=1,
        source_filename="links.csv",
    )
    db_session.add(join_table)
    db_session.flush()
    requested: list[list[str]] = []

    def full_rows():
        raise AssertionError("join target planning decoded full rows")
        yield []

    def narrow_rows(columns):
        requested.append(list(columns))
        yield [("s1", "t1", "2024", "2025")]

    @contextmanager
    def open_stream(_session, _table, **_kwargs):
        yield TieredRowStream(
            columns=["source", "target", "from", "to", "unused_payload"],
            source="test",
            row_count=1,
            iter_batches=full_rows,
            iter_columns=narrow_rows,
        )

    monkeypatch.setattr(input_plan, "open_row_stream", open_stream)
    rel = {
        "relationship_type": "narrow_join",
        "source_columns": ["source"],
        "target_identity_columns": ["id"],
        "join_table_id": str(join_table.id),
        "join_source_columns": ["source"],
        "join_target_columns": ["target"],
        "valid_from_column": "from",
        "valid_to_column": "to",
    }
    store = open_join_target_store(
        db_session,
        mapping_project_id=project.id,
        mapping_tenant_id=project.tenant_id,
        relationships={0: rel},
    )
    try:
        assert requested == [["source", "target", "from", "to"]]
    finally:
        store.close()


def test_interval_union_and_first_seen_order_survive_batching() -> None:
    rel = {
        "relationship_type": "played_for",
        "source_columns": ["player_id"],
        "target_identity_columns": ["team_id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["player_id"],
        "join_target_columns": ["team_id"],
        "valid_from_column": "season",
        "valid_to_column": "season",
    }
    join_rows = [
        {"player_id": "p1", "team_id": "t2", "season": "2021"},
        {"player_id": "p1", "team_id": "t1", "season": "2019"},
        {"player_id": "p1", "team_id": "t2", "season": ""},
        {"player_id": "p1", "team_id": 1.0, "season": "2023"},
        {"player_id": "p2", "team_id": "t1", "season": "2020"},
        {"player_id": "p1", "team_id": "t1", "season": "2018"},
    ]
    rows = [{"player_id": "p2"}, {"player_id": "p1"}, {"player_id": ""}, {"player_id": "p3"}]
    reference = reference_join_targets(rel, join_rows, rows)
    store = JoinTargetStore({0: rel})
    store.add_join_rows([0], join_rows[:2])
    store.add_join_rows([0], join_rows[2:])
    for row_index, row in enumerate(rows):
        store.add_source_row(row_index, row)
    store.build()
    try:
        cursor = store.cursor(0)
        _assert_cursor_matches_reference(cursor, reference, access_order=[0, 1, 2, 3])
        records = list(cursor.records(1))
        assert [identity for identity, _target, _interval in records] == [
            {"team_id": "t2"},
            {"team_id": "t1"},
            {"team_id": 1},
        ]
        assert records[0][2] == (None, None)
        assert records[1][2] == (
            datetime(2018, 1, 1, tzinfo=timezone.utc),
            datetime(2019, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc),
        )
    finally:
        store.close()


def test_identity_hydration_stream_deduplicates_targets_without_losing_edges() -> None:
    rel = {
        "relationship_type": "shared_target",
        "source_columns": ["source_id"],
        "target_identity_columns": ["target_id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
    }
    store = JoinTargetStore({0: rel})
    store.add_join_rows(
        [0],
        [
            {"source_id": "s1", "target_id": "shared"},
            {"source_id": "s2", "target_id": "shared"},
            {"source_id": "s2", "target_id": "other"},
        ],
    )
    store.add_source_row(0, {"source_id": "s1"})
    store.add_source_row(1, {"source_id": "s2"})
    store.build()
    try:
        cursor = store.cursor(0)
        identities = [
            identity_json
            for batch in cursor.identity_batches(batch_size=1)
            for _identity_hash, identity_json in batch
        ]
        assert len(identities) == 2
        assert [identity for identity, _target, _interval in cursor.records(0)] == [
            {"target_id": "shared"}
        ]
        assert [identity for identity, _target, _interval in cursor.records(1)] == [
            {"target_id": "shared"},
            {"target_id": "other"},
        ]
    finally:
        store.close()


def test_monotonic_cursor_streams_one_ordered_result_without_page_queries() -> None:
    rel = {
        "relationship_type": "single_cursor_scan",
        "source_columns": ["source_id"],
        "target_identity_columns": ["id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
    }
    store = JoinTargetStore({0: rel})
    store.add_join_rows(
        [0],
        [{"source_id": index, "target_id": index} for index in range(12)],
    )
    for row_index in range(12):
        store.add_source_key([0], row_index, [row_index])
    store.build()
    queries: list[str] = []
    execute = store.execute_guarded

    def capture(sql: str, parameters: Any = None) -> Any:
        if "SELECT matched.row_index" in sql:
            queries.append(sql)
        return execute(sql, parameters)

    store.execute_guarded = capture  # type: ignore[method-assign]
    try:
        cursor = store.cursor(0)
        resolved = [
            identity
            for row_index in range(12)
            for identity, _target in cursor.resolutions(row_index)
        ]
        assert resolved == [{"id": index} for index in range(12)]
        assert len(queries) == 1
    finally:
        store.close()
