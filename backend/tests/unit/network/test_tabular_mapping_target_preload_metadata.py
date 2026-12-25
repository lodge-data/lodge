"""Metadata guards for direct relationship target preloads."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.materialization import relationship_target_preload


def test_oversized_table_metadata_skips_distinct_key_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A large dimension must not stream all keys just to reject its preload."""
    mapping = SimpleNamespace(
        id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )

    class SessionStub:
        def get(self, model, identifier):
            assert model is DataTable
            assert identifier == mapping.datatable_id
            return SimpleNamespace(row_count=1_000_000)

        def scalars(self, _statement):
            raise AssertionError("oversized target opened the full distinct-key cursor")

    monkeypatch.setattr(
        relationship_target_preload,
        "DIRECT_TARGET_PRELOAD_BYTE_BUDGET",
        256 * 1024 * 1024,
    )
    assert (
        relationship_target_preload.bounded_relationship_target_row_keys(
            SessionStub(),
            target_mapping=mapping,
            target_mapping_ids=[mapping.id],
            target_entity_type="game",
            tenant_id=None,
        )
        is None
    )
