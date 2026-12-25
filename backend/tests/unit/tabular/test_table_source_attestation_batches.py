"""Large source reads authenticate every byte without one oversized SQL payload."""

import json

from backend.core.tables.access import source_rows
from backend.core.tables.access.row_provenance import data_payload


def test_batched_evidence_preserves_order_duplicates_and_complete_unicode_values(monkeypatch):
    monkeypatch.setattr(source_rows, "_MAX_BATCH_BYTES", 1800)
    monkeypatch.setattr(source_rows, "_MAX_BATCH_ROWS", 3)
    rows = [{"name": "雪" * 70, "id": index % 2} for index in range(11)]
    batches = list(source_rows._encoded_batches(rows))
    assert len(batches) > 1
    assert [row for batch, _ in batches for row in batch] == rows
    assert [item["data"] for _, body in batches for item in json.loads(body)] == [
        data_payload(row) for row in rows
    ]
    assert all(len(body.encode()) <= 1800 and len(batch) <= 3 for batch, body in batches)


def test_row_bound_applies_when_values_are_small(monkeypatch):
    monkeypatch.setattr(source_rows, "_MAX_BATCH_ROWS", 2)
    rows = [{"id": i} for i in range(5)]
    assert [len(batch) for batch, _ in source_rows._encoded_batches(rows)] == [2, 2, 1]


def test_single_wide_value_is_not_truncated_or_combined(monkeypatch):
    monkeypatch.setattr(source_rows, "_MAX_BATCH_BYTES", 1000)
    rows = [{"id": 1}, {"value": "x" * 3000}, {"id": 2}]
    batches = list(source_rows._encoded_batches(rows))
    assert [len(batch) for batch, _ in batches] == [1, 1, 1]
    assert json.loads(batches[1][1])[0]["data"] == data_payload(rows[1])


def test_empty_selection_still_passes_through_database_admission():
    assert list(source_rows._encoded_batches([])) == [([], "[]")]
