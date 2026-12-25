from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import duckdb
import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import native_aggregate_relationships
from backend.modules.ontology.tabular_mapping.materialization.native_relationship_sql import (
    _valid_time_bound,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


class _DuckStore:
    def __init__(self) -> None:
        self.connection = duckdb.connect()

    def execute(self, statement: str):
        return self.connection.execute(statement)

    def column_type(self, column: str) -> str:
        rows = self.connection.execute("DESCRIBE lodge_source").fetchall()
        return next(kind for name, kind, *_rest in rows if name == column)

    def column_arrow_type(self, _column: str):
        return pa.string()


def _compile_fixture(
    valid_from: str,
    *,
    valid_to: str = "2026-09-04T23:59:59.999999Z",
    valid_from_column: str | None = "valid_from",
    valid_to_column: str | None = "valid_to",
    fixed_dates: dict[str, str] | None = None,
) -> tuple[_DuckStore, SimpleNamespace, SimpleNamespace]:
    store = _DuckStore()
    store.execute(
        "CREATE TABLE lodge_source(id VARCHAR, target VARCHAR, valid_from VARCHAR, "
        "valid_to VARCHAR)"
    )
    store.execute(
        f"INSERT INTO lodge_source VALUES ('source:α', 'target:关系', '{valid_from}', '{valid_to}')"
    )
    source_id = uuid.UUID("cccccccc-0000-4000-8000-000000000022")
    target_id = uuid.UUID("cccccccc-0000-4000-8000-000000000023")
    store.execute(
        f"CREATE TABLE lodge_source_entities AS SELECT 'source:α' id, 'row:null::α' row_key, "
        f"'{source_id}' source_entity_id"
    )
    store.execute(
        f"CREATE TABLE lodge_targets_0 AS SELECT 'target:关系' \"target\", "
        f"'{target_id}' target_entity_id"
    )
    mapping = SimpleNamespace(
        id=uuid.UUID("cccccccc-0000-4000-8000-000000000002"),
        project_id=uuid.UUID("cccccccc-0000-4000-8000-000000000008"),
    )
    envelope = SimpleNamespace(tenant_id=None, project_branch_id=None)
    resolved = SimpleNamespace(
        join_targets=None,
        relationship={
            "source_columns": ["target"],
            "relationship_type": "unicode:关系",
            "valid_from_column": valid_from_column,
            "valid_to_column": valid_to_column,
            **(fixed_dates or {}),
        },
    )
    validation = MappingValidation(
        entity_type="source",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
    )
    native_aggregate_relationships._compile_mapping(
        store,
        ordinal=0,
        resolved=resolved,
        mapping=mapping,
        validation=validation,
        relationship_projection_envelope=envelope,
    )
    return store, mapping, envelope


@pytest.mark.parametrize("fail_spool", [False, True])
def test_native_compiler_rejects_observations_without_bundle_rows(
    monkeypatch: pytest.MonkeyPatch,
    fail_spool: bool,
) -> None:
    closed = []

    class Store:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def execute(self, _statement: str):
            if fail_spool:
                raise RuntimeError("source spool failed")
            return SimpleNamespace()

        def release_registered_source(self) -> None:
            pass

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(native_aggregate_relationships, "NativeReductionStore", Store)
    monkeypatch.setattr(native_aggregate_relationships, "_supported_join_types", lambda *_: True)
    monkeypatch.setattr(
        native_aggregate_relationships.native_relationship_dimensions,
        "create_source_entities",
        lambda *_args, **_kwargs: 1,
    )
    monkeypatch.setattr(
        native_aggregate_relationships.native_relationship_dimensions,
        "create_targets",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        native_aggregate_relationships, "_validate_source_coverage", lambda *_: None
    )
    monkeypatch.setattr(
        native_aggregate_relationships, "_compile_mapping", lambda *_args, **_kwargs: 1
    )
    monkeypatch.setattr(
        native_aggregate_relationships,
        "record_native_unresolved_targets",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(native_aggregate_relationships, "_validate_observations", lambda *_: 1)
    monkeypatch.setattr(
        native_aggregate_relationships, "_drain_bundles", lambda *_args, **_kwargs: 0
    )
    rows = RowSource(
        count=1,
        columns=["id"],
        factory=lambda: iter(()),
        arrow_columns_factory=lambda _columns: iter([pa.table({"id": ["source"]})]),
    )
    with pytest.raises(
        RuntimeError, match="source spool failed" if fail_spool else "produced no bundle rows"
    ):
        native_aggregate_relationships.compile_native_aggregate_relationship_rows(
            rows=rows,
            mapping=SimpleNamespace(),
            validation=MappingValidation(
                entity_type="source",
                identity_columns=["id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[],
            ),
            projection_envelope=SimpleNamespace(),
            relationship_projection_envelope=SimpleNamespace(),
            resolved_relationship_mappings=[
                SimpleNamespace(join_targets=None, relationship={"source_columns": ["target"]})
            ],
            result=SimpleNamespace(scratch=object()),
            progress_callback=None,
            drain_batch=None,
        )
    assert closed == [True]


@pytest.mark.parametrize("invalid_value", ["not-a-time", "0999", "2026-99-99"])
def test_compiled_invalid_explicit_valid_time_fails_closed(invalid_value: str) -> None:
    store, _mapping, _envelope = _compile_fixture(invalid_value)
    with pytest.raises(RuntimeError, match="1 relationship observations"):
        native_aggregate_relationships._validate_observations(store)
    assert store.execute("SELECT count(*) FROM lodge_relationship_observations").fetchone()[0] == 1


@pytest.mark.parametrize(
    (
        "valid_from_column",
        "valid_to_column",
        "valid_from",
        "valid_to",
        "expected_from",
        "expected_to",
    ),
    [
        ("valid_from", None, "2026-09-04", "ignored", datetime(2026, 9, 4, tzinfo=UTC), None),
        (
            None,
            "valid_to",
            "ignored",
            "2026-09-04",
            None,
            datetime(2026, 9, 4, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        ("valid_from", None, "", "ignored", None, None),
    ],
)
def test_compiled_open_or_blank_bounds_remain_valid(
    valid_from_column: str | None,
    valid_to_column: str | None,
    valid_from: str,
    valid_to: str,
    expected_from: datetime | None,
    expected_to: datetime | None,
) -> None:
    store, _mapping, _envelope = _compile_fixture(
        valid_from,
        valid_to=valid_to,
        valid_from_column=valid_from_column,
        valid_to_column=valid_to_column,
    )
    assert native_aggregate_relationships._validate_observations(store) == 1
    actual_from, actual_to = store.execute(
        "SELECT valid_from, valid_to FROM lodge_relationship_observations"
    ).fetchone()
    assert (actual_from.astimezone(UTC) if actual_from is not None else None) == expected_from
    assert (actual_to.astimezone(UTC) if actual_to is not None else None) == expected_to


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "9999999999999"])
def test_numeric_invalid_time_bounds_fail_closed(literal: str) -> None:
    store = _DuckStore()
    store.execute("CREATE TABLE lodge_source(value DOUBLE)")
    store.execute(f"INSERT INTO lodge_source VALUES (CAST('{literal}' AS DOUBLE))")
    _bound, invalid = _valid_time_bound(store, "value", edge="from")
    assert store.execute(f"SELECT {invalid} FROM lodge_source source").fetchone()[0] is True


def test_native_bundle_fold_matches_existing_interval_merge() -> None:
    store, mapping, envelope = _compile_fixture(
        "2026-09-04", valid_to="ignored", valid_to_column=None
    )
    store.execute(
        """
        INSERT INTO lodge_relationship_observations (
            row_key, source_entity_id, target_entity_id, relationship_id, evidence_id,
            bundle_id, mapping_ordinal, valid_from, valid_to, invalid
        )
        SELECT row_key, source_entity_id, target_entity_id, relationship_id, evidence_id,
               bundle_id, mapping_ordinal, TIMESTAMPTZ '2026-09-01 00:00:00+00',
               TIMESTAMPTZ '2026-09-03 00:00:00+00', FALSE
        FROM lodge_relationship_observations
        """
    )
    result = SimpleNamespace(
        pending_tabular_relationship_bundle_values=[],
        pending_relationship_ids=set(),
        observe_relationship_id=lambda _relationship_id: None,
    )
    count = native_aggregate_relationships._drain_bundles(
        store,
        result=result,
        mapping=mapping,
        projection_envelope=SimpleNamespace(run_id=uuid.uuid4()),
        relationship_projection_envelope=SimpleNamespace(
            run_id=uuid.uuid4(), tenant_id=envelope.tenant_id, project_branch_id=None
        ),
        drain_batch=None,
        source_rows=RowSource.from_list([]),
        progress_callback=lambda *_args: None,
    )
    assert count == 1
    bundle = result.pending_tabular_relationship_bundle_values[0]
    assert bundle["valid_from_values"][0].astimezone(UTC) == datetime(2026, 9, 1, tzinfo=UTC)
    assert bundle["valid_to_values"] == [datetime(2026, 9, 3, tzinfo=UTC)]


@pytest.mark.parametrize(
    ("valid_from_column", "fixed_dates", "expected_from", "expected_to"),
    [
        # A roster with no date column: the mapping's date stamps the edge.
        (None, {"valid_from_date": "2025-08-01"}, datetime(2025, 8, 1, tzinfo=UTC), None),
        # A fixed end beside a column start; a year ends on its last instant.
        (
            "valid_from",
            {"valid_to_date": "2026"},
            datetime(2026, 9, 4, tzinfo=UTC),
            datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
    ],
)
def test_compiled_fixed_mapping_dates_stamp_every_observation(
    valid_from_column: str | None,
    fixed_dates: dict[str, str],
    expected_from: datetime | None,
    expected_to: datetime | None,
) -> None:
    store, _mapping, _envelope = _compile_fixture(
        "2026-09-04",
        valid_to="not-a-time-but-unread",
        valid_from_column=valid_from_column,
        valid_to_column=None,
        fixed_dates=fixed_dates,
    )
    assert native_aggregate_relationships._validate_observations(store) == 1
    actual_from, actual_to = store.execute(
        "SELECT valid_from, valid_to FROM lodge_relationship_observations"
    ).fetchone()
    assert (actual_from.astimezone(UTC) if actual_from is not None else None) == expected_from
    assert (actual_to.astimezone(UTC) if actual_to is not None else None) == expected_to


def test_compiled_fixed_end_before_column_start_fails_closed() -> None:
    store, _mapping, _envelope = _compile_fixture(
        "2026-09-04",
        valid_to_column=None,
        fixed_dates={"valid_to_date": "2025-08-01"},
    )
    with pytest.raises(RuntimeError, match="1 relationship observations"):
        native_aggregate_relationships._validate_observations(store)
