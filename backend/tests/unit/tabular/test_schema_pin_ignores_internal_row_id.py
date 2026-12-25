"""The materialization schema pin sets the internal row-id column aside."""

from __future__ import annotations

import uuid

from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.source_snapshot import (
    schema_matches_pin,
)

COLUMNS = [{"name": "id", "type": "TEXT"}, {"name": "mag", "type": "DOUBLE"}]


def _table(columns: list[dict]) -> DataTable:
    return DataTable(
        id=uuid.UUID(int=7),
        project_id=uuid.UUID(int=1),
        display_name="quakes",
        pg_table_name="data_quakes",
        columns=columns,
        row_count=3,
    )


def test_a_pin_taken_with_the_row_id_listed_still_matches_without_it() -> None:
    pinned = schema_fingerprint(
        _table([*COLUMNS, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}])
    )
    assert schema_matches_pin(_table(COLUMNS), pinned)


def test_a_pin_taken_without_the_row_id_still_matches_with_it() -> None:
    pinned = schema_fingerprint(_table(COLUMNS))
    assert schema_matches_pin(
        _table([*COLUMNS, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}]), pinned
    )


def test_the_exact_pin_matches_and_real_drift_still_does_not() -> None:
    pinned = schema_fingerprint(_table(COLUMNS))
    assert schema_matches_pin(_table(COLUMNS), pinned)
    assert not schema_matches_pin(
        _table([{"name": "id", "type": "TEXT"}, {"name": "mag", "type": "TEXT"}]), pinned
    )
    assert not schema_matches_pin(_table([*COLUMNS, {"name": "depth", "type": "DOUBLE"}]), pinned)


def test_the_refresh_recognises_both_stale_schema_spellings() -> None:
    from types import SimpleNamespace

    from backend.modules.ontology.tabular_mapping.common import STALE_SCHEMA_ERRORS
    from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
        run_failed_for_stale_schema,
    )

    for message in STALE_SCHEMA_ERRORS:
        assert run_failed_for_stale_schema(
            SimpleNamespace(failures=[{"error": message}], error=None)
        )
        assert run_failed_for_stale_schema(SimpleNamespace(failures=[], error=message))
    assert not run_failed_for_stale_schema(
        SimpleNamespace(failures=[{"error": "row 3 has no id"}], error=None)
    )
