"""The package facade must not leak a caller's row reader to later materializations."""

from __future__ import annotations

import pytest

import backend.modules.ontology.tabular_mapping as mapping
import backend.modules.ontology.tabular_mapping.service as service

pytestmark = pytest.mark.unit


def test_temporary_row_reader_is_restored_after_success_and_failure(monkeypatch) -> None:
    original_reader = service.open_row_stream
    replacement_reader = object()
    monkeypatch.setattr(mapping, "open_row_stream", replacement_reader)

    def succeed(*_args, **_kwargs):
        assert service.open_row_stream is replacement_reader
        return "completed"

    monkeypatch.setattr(service, "materialize_tabular_ontology_mapping", succeed)
    assert mapping.materialize_tabular_ontology_mapping() == "completed"
    assert service.open_row_stream is original_reader

    def fail(*_args, **_kwargs):
        assert service.open_row_stream is replacement_reader
        raise RuntimeError("materialization failed")

    monkeypatch.setattr(service, "materialize_tabular_ontology_mapping", fail)
    with pytest.raises(RuntimeError, match="materialization failed"):
        mapping.materialize_tabular_ontology_mapping()
    assert service.open_row_stream is original_reader
