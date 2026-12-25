"""Table metadata obeys the same column boundary as table values."""

import uuid

from backend.core.tables.access.metadata import table_metadata
from backend.models.tables.data_tables import DataTable
from backend.tests.support.table_access import viewer_governor


def test_metadata_hides_restricted_columns_and_stored_population() -> None:
    columns = [{"name": "public", "type": "TEXT"}, {"name": "Salary", "type": "BIGINT"}]
    table = DataTable(
        project_id=uuid.uuid4(),
        display_name="Compensation",
        pg_table_name="data_metadata_probe",
        columns=columns,
        expected_schema=columns,
        schema_overrides={"public": "TEXT", "Salary": "BIGINT"},
        row_count=412,
        content_hash="private-population-fingerprint",
    )
    read = table_metadata(None, table, governor=viewer_governor(hidden={"salary"}))
    assert read.columns == [{"name": "public", "type": "TEXT"}]
    assert read.expected_schema == read.columns
    assert read.schema_overrides == {"public": "TEXT"}
    assert read.column_count == 1
    assert read.row_count is None
    assert read.content_hash is None


def test_empty_table_has_a_certified_zero_when_counts_requested() -> None:
    table = DataTable(
        project_id=uuid.uuid4(),
        display_name="Empty",
        pg_table_name="data_empty_probe",
        columns=[],
        row_count=0,
    )
    read = table_metadata(None, table, governor=viewer_governor(), include_counts=True)
    assert read.row_count == 0


def test_omitting_columns_retains_only_the_visible_column_count() -> None:
    table = DataTable(
        project_id=uuid.uuid4(),
        display_name="Restricted",
        pg_table_name="data_column_probe",
        columns=[{"name": "public"}, {"name": "private"}],
    )
    read = table_metadata(
        None,
        table,
        governor=viewer_governor(hidden={"private"}),
        include_columns=False,
    )
    assert read.columns == []
    assert read.column_count == 1


def test_colliding_folded_names_cannot_expose_a_restricted_column() -> None:
    table = DataTable(
        project_id=uuid.uuid4(),
        display_name="Collision",
        pg_table_name="data_fold_probe",
        columns=[{"name": "STRASSE"}, {"name": "Straße"}, {"name": "public"}],
    )
    read = table_metadata(None, table, governor=viewer_governor(hidden={"strasse"}))
    assert read.columns == [{"name": "public"}]
    assert read.column_count == 1
