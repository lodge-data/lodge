"""Unit tests for the snapshot diff helper.

Pure tests — no DB, no session. Verifies the recursive diff's
shape + identity semantics for name-keyed lists.
"""

from __future__ import annotations

import pytest

from backend.modules.versions.core.diff import (
    SnapshotDiff,
    diff_snapshots,
    diff_to_dict,
)

pytestmark = pytest.mark.unit


class TestScalarChanges:
    def test_unchanged_fields_counted(self) -> None:
        diff = diff_snapshots(
            {"a": 1, "b": "x", "c": True},
            {"a": 1, "b": "x", "c": True},
        )
        assert diff.scalar_changes == []
        assert diff.unchanged == 3

    def test_changed_scalar(self) -> None:
        diff = diff_snapshots({"name": "Old"}, {"name": "New"})
        assert len(diff.scalar_changes) == 1
        assert diff.scalar_changes[0].path == "name"
        assert diff.scalar_changes[0].before == "Old"
        assert diff.scalar_changes[0].after == "New"

    def test_nested_dict_path(self) -> None:
        # Changes inside a nested dict surface with a dotted path.
        diff = diff_snapshots(
            {"irb": {"protocol_number": "IRB-1", "review_type": "Exempt"}},
            {"irb": {"protocol_number": "IRB-2", "review_type": "Exempt"}},
        )
        assert len(diff.scalar_changes) == 1
        assert diff.scalar_changes[0].path == "irb.protocol_number"
        assert diff.scalar_changes[0].before == "IRB-1"
        assert diff.scalar_changes[0].after == "IRB-2"

    def test_added_and_removed_keys(self) -> None:
        diff = diff_snapshots(
            {"a": 1, "b": 2},
            {"a": 1, "c": 3},
        )
        # ``b`` removed, ``c`` added. Both render as scalar changes.
        paths = {(c.path, c.before, c.after) for c in diff.scalar_changes}
        assert paths == {("b", 2, None), ("c", None, 3)}

    def test_none_to_value(self) -> None:
        diff = diff_snapshots({"v": None}, {"v": 5})
        assert len(diff.scalar_changes) == 1
        assert diff.scalar_changes[0].before is None
        assert diff.scalar_changes[0].after == 5


class TestNamedListDiff:
    def test_identical_columns_count_as_unchanged(self) -> None:
        # Lists of {name, type} that are byte-identical should
        # increment the ``unchanged`` counter exactly once, not
        # once per element. The history UI's reassurance line
        # ("N fields unchanged") would be meaningless otherwise.
        diff = diff_snapshots(
            {"columns": [{"name": "id", "type": "int"}]},
            {"columns": [{"name": "id", "type": "int"}]},
        )
        assert diff.named_list_diffs == []
        assert diff.unchanged == 1

    def test_added_and_removed_columns(self) -> None:
        diff = diff_snapshots(
            {"columns": [{"name": "id", "type": "int"}]},
            {"columns": [{"name": "id", "type": "int"}, {"name": "email", "type": "text"}]},
        )
        assert len(diff.named_list_diffs) == 1
        nld = diff.named_list_diffs[0]
        assert nld.path == "columns"
        assert [a.name for a in nld.added] == ["email"]
        assert nld.removed == []
        assert nld.modified == []

    def test_modified_column_type(self) -> None:
        # Same name, different type — a modified entry with both
        # before + after. The UI uses both to render "int → text".
        diff = diff_snapshots(
            {"columns": [{"name": "id", "type": "int"}]},
            {"columns": [{"name": "id", "type": "text"}]},
        )
        nld = diff.named_list_diffs[0]
        assert len(nld.modified) == 1
        m = nld.modified[0]
        assert m.name == "id"
        assert m.before == {"name": "id", "type": "int"}
        assert m.after == {"name": "id", "type": "text"}

    def test_removed_column(self) -> None:
        diff = diff_snapshots(
            {"columns": [{"name": "id", "type": "int"}, {"name": "email", "type": "text"}]},
            {"columns": [{"name": "id", "type": "int"}]},
        )
        nld = diff.named_list_diffs[0]
        assert [r.name for r in nld.removed] == ["email"]


class TestOpaqueListChange:
    def test_sample_rows_reported_by_length(self) -> None:
        # Sample rows have no natural identity key — we fall back
        # to an opaque length-only change.
        diff = diff_snapshots(
            {"sample_rows": [{"id": 1}, {"id": 2}]},
            {"sample_rows": [{"id": 1}, {"id": 2}, {"id": 3}]},
        )
        assert len(diff.opaque_list_changes) == 1
        oc = diff.opaque_list_changes[0]
        assert oc.path == "sample_rows"
        assert len(oc.before) == 2
        assert len(oc.after) == 3

    def test_identical_opaque_lists_counted_as_unchanged(self) -> None:
        diff = diff_snapshots(
            {"sample_rows": [{"id": 1}]},
            {"sample_rows": [{"id": 1}]},
        )
        assert diff.opaque_list_changes == []
        assert diff.unchanged == 1

    def test_sample_rows_with_name_column_stays_opaque(self) -> None:
        # A datatable with a column literally called ``name`` would
        # otherwise qualify for the name-keyed diff path, which
        # would leak full row contents (name, other scalar columns)
        # onto the wire. The path-tail guard forces the opaque
        # (length-only) branch so row data never escapes.
        diff = diff_snapshots(
            {"sample_rows": [{"name": "Alice", "age": 30}]},
            {"sample_rows": [{"name": "Alice", "age": 30}, {"name": "Bob", "age": 25}]},
        )
        assert diff.named_list_diffs == []
        assert len(diff.opaque_list_changes) == 1
        oc = diff.opaque_list_changes[0]
        assert oc.path == "sample_rows"
        # The raw row dicts never make it into diff_to_dict's
        # output — only lengths.
        out = diff_to_dict(diff)
        assert out["opaque_list_changes"][0] == {
            "path": "sample_rows",
            "before_length": 1,
            "after_length": 2,
        }

    def test_chunk_sample_with_name_key_stays_opaque(self) -> None:
        # Same guard for document chunk_sample.
        diff = diff_snapshots(
            {"chunk_sample": [{"name": "chunk-0", "text": "secret-alpha"}]},
            {"chunk_sample": [{"name": "chunk-0", "text": "secret-beta"}]},
        )
        assert diff.named_list_diffs == []
        assert len(diff.opaque_list_changes) == 1

    def test_recursion_depth_guard(self) -> None:
        # Build a dict deeper than _MAX_DEPTH on BOTH sides (the
        # guard only fires on keys present in both, which is the
        # recurse path). Asserts the helper raises ValueError
        # rather than crashing on RecursionError.
        def build_deep(levels: int, leaf) -> dict:
            root: dict = {"v": None}
            cur = root
            for _ in range(levels):
                cur["v"] = {"v": leaf}
                cur = cur["v"]
            return root

        before = build_deep(30, 1)
        after = build_deep(30, 2)
        with pytest.raises(ValueError, match="max nesting depth"):
            diff_snapshots(before, after)


class TestSerializedDict:
    def test_shape(self) -> None:
        diff = diff_snapshots(
            {"name": "Old", "columns": [{"name": "id", "type": "int"}]},
            {"name": "New", "columns": [{"name": "id", "type": "text"}]},
        )
        out = diff_to_dict(diff)
        assert set(out.keys()) == {
            "scalar_changes",
            "named_list_diffs",
            "opaque_list_changes",
            "unchanged",
        }
        assert len(out["scalar_changes"]) == 1
        assert len(out["named_list_diffs"]) == 1
        assert len(out["named_list_diffs"][0]["modified"]) == 1

    def test_opaque_list_omits_raw_values(self) -> None:
        # Serialized form carries counts only — sample_rows can be
        # up to 1k elements and shipping them all in a diff
        # response would dwarf the actual changes.
        diff = diff_snapshots(
            {"sample_rows": [{"id": i} for i in range(100)]},
            {"sample_rows": [{"id": i} for i in range(120)]},
        )
        out = diff_to_dict(diff)
        entry = out["opaque_list_changes"][0]
        assert entry == {
            "path": "sample_rows",
            "before_length": 100,
            "after_length": 120,
        }


class TestEdgeCases:
    def test_empty_snapshots(self) -> None:
        diff = diff_snapshots({}, {})
        assert isinstance(diff, SnapshotDiff)
        assert diff.unchanged == 0

    def test_type_change(self) -> None:
        # dict → scalar collapses to a single scalar change entry
        # so the UI doesn't have to special-case it.
        diff = diff_snapshots({"v": {"nested": 1}}, {"v": "replaced"})
        # One scalar change at ``v``.
        assert any(c.path == "v" for c in diff.scalar_changes)

    def test_empty_list_vs_populated_name_keyed_list_uses_names(self) -> None:
        # The populated side proves the list element shape, so
        # empty → named entries can render as added chips instead
        # of a length-only opaque change.
        diff = diff_snapshots(
            {"columns": []},
            {"columns": [{"name": "a", "type": "int"}]},
        )
        assert len(diff.opaque_list_changes) == 0
        assert diff.named_list_diffs[0].added[0].name == "a"
