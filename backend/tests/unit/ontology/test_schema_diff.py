"""Tests for the schema snapshot diff helper."""

from __future__ import annotations

import pytest

from backend.modules.schema_history import diff_schemas

pytestmark = pytest.mark.unit


class TestDiffSchemas:
    def test_none_before_treats_all_as_added(self) -> None:
        after = [{"name": "a", "type": "int"}, {"name": "b", "type": "text"}]
        diff = diff_schemas(None, after)
        assert diff.added == after
        assert diff.removed == []
        assert diff.type_changed == []

    def test_add_column(self) -> None:
        diff = diff_schemas(
            [{"name": "a", "type": "int"}],
            [{"name": "a", "type": "int"}, {"name": "b", "type": "text"}],
        )
        assert diff.added == [{"name": "b", "type": "text"}]
        assert diff.removed == []
        assert diff.type_changed == []

    def test_remove_column(self) -> None:
        diff = diff_schemas(
            [{"name": "a", "type": "int"}, {"name": "b", "type": "text"}],
            [{"name": "a", "type": "int"}],
        )
        assert diff.removed == [{"name": "b", "type": "text"}]
        assert diff.added == []

    def test_type_change(self) -> None:
        diff = diff_schemas(
            [{"name": "a", "type": "int"}],
            [{"name": "a", "type": "bigint"}],
        )
        assert diff.added == []
        assert diff.removed == []
        assert diff.type_changed == [{"name": "a", "from_type": "int", "to_type": "bigint"}]

    def test_mixed_changes(self) -> None:
        diff = diff_schemas(
            [
                {"name": "a", "type": "int"},
                {"name": "b", "type": "text"},
            ],
            [
                {"name": "a", "type": "bigint"},
                {"name": "c", "type": "uuid"},
            ],
        )
        assert diff.added == [{"name": "c", "type": "uuid"}]
        assert diff.removed == [{"name": "b", "type": "text"}]
        assert diff.type_changed == [{"name": "a", "from_type": "int", "to_type": "bigint"}]

    def test_is_empty_when_identical(self) -> None:
        same = [{"name": "a", "type": "int"}]
        diff = diff_schemas(same, same)
        assert diff.is_empty is True

    def test_ignores_non_dict_entries(self) -> None:
        """Producer may slip a bogus entry (None or a string); the
        differ must ignore it instead of raising."""
        diff = diff_schemas(
            [{"name": "a", "type": "int"}, None, "oops"],  # type: ignore[list-item]
            [{"name": "a", "type": "int"}],
        )
        assert diff.is_empty is True
