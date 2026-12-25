"""Entity phase cleanup preserves the raw source needed by relationships."""

from unittest.mock import Mock

from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    release_entity_phase_sources,
)


def test_release_distinct_prepared_source_after_shadows() -> None:
    order = []
    rows = RowSource(count=0, factory=lambda: iter(()), close=lambda: order.append("rows"))
    raw = RowSource.from_list([])
    shadows = Mock()
    shadows.close.side_effect = lambda: order.append("shadows")
    release_entity_phase_sources(rows, raw, shadows)
    rows.close()
    assert order == ["shadows", "rows"]


def test_preserve_same_source_for_relationships() -> None:
    close = Mock()
    rows = RowSource(count=0, factory=lambda: iter(()), close=close)
    release_entity_phase_sources(rows, rows, None)
    close.assert_not_called()


def test_preserve_shared_native_owner_for_relationships() -> None:
    close = Mock()
    owner = Mock()
    rows = RowSource(count=0, factory=lambda: iter(()), close=close, native_store=owner)
    raw = RowSource(count=0, factory=lambda: iter(()), native_store=owner)
    release_entity_phase_sources(rows, raw, None)
    close.assert_not_called()


def test_cleanup_error_propagates_before_relationship_work() -> None:
    import pytest

    close = Mock()
    rows = RowSource(count=0, factory=lambda: iter(()), close=close)
    shadows = Mock()
    shadows.close.side_effect = OSError("scratch close failed")
    with pytest.raises(OSError, match="scratch close failed"):
        release_entity_phase_sources(rows, None, shadows)
    close.assert_not_called()
