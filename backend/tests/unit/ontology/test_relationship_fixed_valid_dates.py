"""Fixed valid-time dates declared on a relationship mapping entry.

The motivating failure: a roster table with no date column could not date its
membership edges, so an agent patched 57 relationships one by one to start on
August 1. A mapping entry now declares ``valid_from_date`` / ``valid_to_date``
once; each bound takes a source column or a fixed date, never both.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.valid_time import (
    relationship_declares_interval,
    relationship_valid_interval,
)
from backend.modules.ontology.tabular_mapping.validation.relationships import (
    _validate_relationship_mapping,
    _validate_valid_time,
)

pytestmark = pytest.mark.unit

UTC = timezone.utc
AUGUST_FIRST = datetime(2025, 8, 1, tzinfo=UTC)


def _table(*columns: str) -> DataTable:
    return DataTable(
        display_name="Roster",
        pg_table_name="test_roster",
        columns=[{"name": column, "type": "TEXT"} for column in columns],
    )


def _rel(**bounds: Any) -> dict[str, Any]:
    return {"relationship_type": "member_of", **bounds}


# --- resolving the interval -------------------------------------------------


def test_fixed_valid_from_dates_every_row_without_reading_it() -> None:
    rel = _rel(valid_from_date="2025-08-01")
    for row in ({"team_id": "t1"}, {"team_id": "t2", "season": "1999"}, {}):
        assert relationship_valid_interval(rel, row, idx_label="rel") == (AUGUST_FIRST, None)


def test_column_bound_still_reads_the_row() -> None:
    rel = _rel(valid_from_column="joined_on")
    assert relationship_valid_interval(rel, {"joined_on": "2025-08-01"}, idx_label="rel") == (
        AUGUST_FIRST,
        None,
    )
    assert relationship_valid_interval(rel, {"joined_on": ""}, idx_label="rel") == (None, None)


def test_non_string_column_reference_is_rejected() -> None:
    with pytest.raises(RowDataError, match="must name a source column"):
        relationship_valid_interval(_rel(valid_from_column=42), {}, idx_label="rel")


def test_fixed_end_and_column_start_combine_with_cell_rules() -> None:
    rel = _rel(valid_from_column="season", valid_to_date="2026-05-31")
    assert relationship_valid_interval(rel, {"season": "2025"}, idx_label="rel") == (
        datetime(2025, 1, 1, tzinfo=UTC),
        datetime(2026, 5, 31, 23, 59, 59, 999999, tzinfo=UTC),
    )


def test_fixed_year_end_covers_the_whole_year() -> None:
    rel = _rel(valid_from_date="2025", valid_to_date="2025")
    assert relationship_valid_interval(rel, {}, idx_label="rel") == (
        datetime(2025, 1, 1, tzinfo=UTC),
        datetime(2025, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
    )


def test_row_start_after_fixed_end_is_a_row_error() -> None:
    rel = _rel(valid_from_column="joined_on", valid_to_date="2025-08-01")
    with pytest.raises(RowDataError, match="is after"):
        relationship_valid_interval(rel, {"joined_on": "2025-09-01"}, idx_label="rel")


def test_undated_mode_wins_over_everything() -> None:
    rel = _rel(valid_time_mode="undated", valid_from_date="2025-08-01")
    assert relationship_valid_interval(rel, {}, idx_label="rel") == (None, None)


@pytest.mark.parametrize(
    ("bounds", "declared"),
    [
        ({}, False),
        ({"valid_from_column": ""}, False),
        ({"valid_from_column": "joined_on"}, True),
        ({"valid_to_date": "2026-05-31"}, True),
        ({"valid_from_date": "2025-08-01", "valid_to_column": "left_on"}, True),
    ],
)
def test_declares_interval_counts_columns_and_fixed_dates(
    bounds: dict[str, str], declared: bool
) -> None:
    assert relationship_declares_interval(_rel(**bounds)) is declared


# --- validation ---------------------------------------------------------------


def test_validation_accepts_a_column_or_a_fixed_date_per_bound() -> None:
    table = _table("team_id", "joined_on")
    _validate_valid_time(table, rel=_rel(valid_from_date="2025-08-01"), idx=0)
    _validate_valid_time(table, rel=_rel(valid_from_column="joined_on"), idx=0)
    _validate_valid_time(
        table, rel=_rel(valid_from_column="joined_on", valid_to_date="2026-05-31"), idx=0
    )
    _validate_valid_time(table, rel=_rel(valid_from_date="2025-08-01T12:00:00Z"), idx=0)


def test_validation_refuses_a_column_and_a_fixed_date_on_one_bound() -> None:
    table = _table("team_id", "joined_on")
    with pytest.raises(MappingValidationError, match="both valid_from_column and valid_from_date"):
        _validate_valid_time(
            table, rel=_rel(valid_from_column="joined_on", valid_from_date="2025-08-01"), idx=0
        )


@pytest.mark.parametrize("value", ["August 1", "2025-13-01", "0999", "   "])
def test_validation_refuses_an_unparseable_fixed_date(value: str) -> None:
    with pytest.raises(MappingValidationError, match=r"relationship_mappings\[3\]\.valid_to_date"):
        _validate_valid_time(_table("team_id"), rel=_rel(valid_to_date=value), idx=3)


@pytest.mark.parametrize("value", [20250801, ["2025-08-01"], True])
def test_validation_refuses_a_fixed_date_that_is_not_text(value: Any) -> None:
    with pytest.raises(MappingValidationError, match="must be a date string"):
        _validate_valid_time(_table("team_id"), rel=_rel(valid_from_date=value), idx=0)


def test_validation_refuses_fixed_dates_in_the_wrong_order() -> None:
    with pytest.raises(MappingValidationError, match="is after valid_to_date"):
        _validate_valid_time(
            _table("team_id"),
            rel=_rel(valid_from_date="2026-01-01", valid_to_date="2025-08-01"),
            idx=0,
        )


def test_validation_refuses_a_missing_column_even_beside_a_fixed_date() -> None:
    with pytest.raises(MappingValidationError, match="valid_to_column"):
        _validate_valid_time(
            _table("team_id"),
            rel=_rel(valid_from_date="2025-08-01", valid_to_column="left_on"),
            idx=0,
        )


def test_undated_mapping_refuses_fixed_dates() -> None:
    rel = {
        **_rel(valid_time_mode="undated", valid_from_date="2025-08-01"),
        "source_columns": ["team_id"],
        "target_identity_columns": ["team_id"],
    }
    with pytest.raises(MappingValidationError, match="validity dates"):
        _validate_relationship_mapping(
            None,  # type: ignore[arg-type]  # refused before any lookup
            datatable=_table("team_id"),
            tenant_id=None,
            rel=rel,
            idx=0,
            mapping_config={},
        )
