"""A source column spelled like a Lodge column stays user data."""

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ACCESS_TUPLE_COLUMN,
    INTERNAL_ROW_ID_COLUMN,
    source_columns_as_user_data,
)


def test_reserved_names_become_user_columns_and_others_are_kept() -> None:
    columns = ["id", "Name", INTERNAL_ROW_ID_COLUMN, INTERNAL_ACCESS_TUPLE_COLUMN]

    assert source_columns_as_user_data(columns) == [
        "id",
        "Name",
        "row_id",
        "lodge_access_tuple",
    ]


def test_a_renamed_column_never_displaces_a_real_one() -> None:
    # The reserved name comes first, so a naive pass would hand it ``row_id``
    # and rename the source's own ``row_id`` column.
    columns = [INTERNAL_ROW_ID_COLUMN, "row_id", "row_id_1"]

    assert source_columns_as_user_data(columns) == ["row_id_2", "row_id", "row_id_1"]
