"""Column references that are not on the DataTable fail as mapping errors.

Upload stores source headers as lowercase identifiers, so a caller that
sends the original header (``CustID``) must get a 422-class
``MappingValidationError`` naming the stored column, not a raw
``ValueError`` from the identifier guard (which surfaced as an HTTP 500).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.security.sql_safety import InvalidIdentifierError
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.validation.fields import (
    _validate_columns,
    _validate_time_series_properties,
)

pytestmark = pytest.mark.unit

_TABLE = SimpleNamespace(
    columns=[
        {"name": "custid", "type": "TEXT"},
        {"name": "name", "type": "TEXT"},
        {"name": "custtier_c", "type": "TEXT"},
        {"name": "groupcode", "type": "TEXT"},
        {"name": "__row_id", "type": "TEXT"},
    ]
)


@pytest.mark.parametrize(
    ("sent", "stored"),
    [("CustID", "custid"), ("CustTier_c", "custtier_c"), ("GroupCode", "groupcode")],
)
def test_source_header_names_the_stored_column(sent: str, stored: str) -> None:
    with pytest.raises(MappingValidationError) as excinfo:
        _validate_columns(_TABLE, [sent], "identity_columns")
    message = str(excinfo.value)
    assert f"identity_columns column {sent!r} is not on this DataTable." in message
    assert f"use {stored!r}" in message


def test_unrelated_column_lists_source_columns_without_metadata() -> None:
    with pytest.raises(MappingValidationError) as excinfo:
        _validate_columns(_TABLE, ["Region"], "property_mappings[0].column")
    message = str(excinfo.value)
    assert "Columns on this table: custid, custtier_c, groupcode, name." in message
    assert "__row_id" not in message


def test_stored_column_names_validate() -> None:
    assert _validate_columns(_TABLE, ["custid"], "identity_columns") == ["custid"]


def test_unsafe_identifier_on_the_table_raises_the_422_identifier_error() -> None:
    table = SimpleNamespace(columns=[{"name": "Bad Name", "type": "TEXT"}])
    with pytest.raises(InvalidIdentifierError, match="Invalid column name"):
        _validate_columns(table, ["Bad Name"], "name_column")


def test_time_series_columns_use_the_same_hint() -> None:
    mapping_config = {
        "time_series_properties": [
            {
                "property": "tier",
                "timestamp_column": "CustID",
                "value_column": "custtier_c",
                "value_type": "string",
            }
        ]
    }
    with pytest.raises(MappingValidationError, match="use 'custid'"):
        _validate_time_series_properties(
            mapping_config,
            datatable=_TABLE,
            aggregation="time_series",
            identity_columns=["custid"],
            property_mappings=[],
            name_column=None,
        )
