"""Authenticated row restrictions are bound to their data, table and source owners."""

import json
import uuid

import pytest

from backend.core.tables.access.row_provenance import (
    ROW_PROVENANCE_COLUMN,
    InvalidRowProvenance,
    RowProvenance,
)


def test_rule_provenance_cannot_be_forged_or_replayed_onto_other_data():
    project, table, rule, requirement = (uuid.uuid4() for _ in range(4))
    signer = RowProvenance(project, table, b"x" * 32)
    row = {"person": "Alice", "score": 17, "__row_id": "stable-row"}
    sources = {"read": {f"rule:{rule}": str(requirement)}}
    row[ROW_PROVENANCE_COLUMN] = signer.stamp(row, sources)
    assert signer.sources(row) == sources
    for altered in ({**row, "score": 18}, {**row, "__row_id": "other-row"}):
        with pytest.raises(InvalidRowProvenance):
            signer.sources(altered)
    for other in (
        RowProvenance(project, uuid.uuid4(), b"x" * 32),
        RowProvenance(uuid.uuid4(), table, b"x" * 32),
        RowProvenance(project, table, b"y" * 32),
    ):
        with pytest.raises(InvalidRowProvenance):
            other.sources(row)
    evidence = json.loads(row[ROW_PROVENANCE_COLUMN])
    evidence["sources"] = {}
    with pytest.raises(InvalidRowProvenance):
        signer.sources({**row, ROW_PROVENANCE_COLUMN: json.dumps(evidence)})


def test_legacy_tuple_remains_an_independent_floor():
    signer = RowProvenance(uuid.uuid4(), uuid.uuid4(), b"x" * 32)
    requirement = str(uuid.uuid4())
    assert signer.sources({"__lodge_access_tuple": requirement}) == {
        "read": {"legacy": requirement}
    }
    assert signer.sources({"value": "open"}) == {}


def test_nested_large_values_are_authenticated_without_truncation():
    signer = RowProvenance(uuid.uuid4(), uuid.uuid4(), b"x" * 32)
    row = {"nested": {"values": ["value" * 5000, 2, None, False]}}
    evidence = signer.stamp(row, {})
    assert signer.sources({**row, ROW_PROVENANCE_COLUMN: evidence}) == {}
    changed = {"nested": {"values": ["value" * 5000 + "different", 2, None, False]}}
    with pytest.raises(InvalidRowProvenance):
        signer.sources({**changed, ROW_PROVENANCE_COLUMN: evidence})
