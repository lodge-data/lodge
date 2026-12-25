"""Compare two snapshots of the same asset.

Generic recursive dict diff tuned for the shape of the snapshot
payloads that the asset snapshot recorders emit:

- Scalar fields (``str``, ``int``, ``bool``, ``float``, ``None``):
  compared with ``==``; changed values land in ``scalar_changes``.
- Dict-valued fields: recurse with a dotted path prefix so nested
  changes like ``irb.protocol_number`` surface as a single entry.
- **Lists of dicts with a ``name`` key** (like ``columns``,
  ``codes``, ``sample_rows`` when schema-like): treated as a set
  keyed on ``name`` — added / removed / modified entries are
  returned separately so the UI can render add/remove/change
  chips instead of one opaque "list changed" marker.
- Other lists: compared atomically — any difference shows up as a
  ``list_changes`` entry with the full old + new lists. This is
  the path ``sample_rows`` takes (rows don't have a natural
  identity key across snapshots).

The caller validates that the two snapshots belong to the same
``(asset_kind, asset_id)`` — this module is opaque-payload-only
and doesn't know about kind semantics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ScalarChange:
    """One top-level or nested scalar that differs between the
    two snapshots. ``path`` is dotted (``"irb.protocol_number"``)."""

    path: str
    before: Any
    after: Any


@dataclass
class ListItemChange:
    """One entry in a name-keyed list diff."""

    name: str
    before: Optional[dict[str, Any]] = None
    after: Optional[dict[str, Any]] = None


@dataclass
class NamedListDiff:
    """Per-list add/remove/modify set when both snapshots'
    lists are dict-of-name arrays."""

    path: str
    added: list[ListItemChange] = field(default_factory=list)
    removed: list[ListItemChange] = field(default_factory=list)
    modified: list[ListItemChange] = field(default_factory=list)


@dataclass
class OpaqueListChange:
    """Fallback for lists that aren't name-keyed or don't share
    element shapes. ``before`` / ``after`` are the raw lists so
    the UI can render a simple "length N → M" summary without
    needing to know the element type."""

    path: str
    before: list[Any]
    after: list[Any]


@dataclass
class SnapshotDiff:
    """Structured diff of two snapshot dicts.

    ``unchanged`` is a count, not a list, because dumping every
    unchanged key onto the wire for a large snapshot would dwarf
    the actual changes. The UI uses the count only for a
    reassurance line ("42 fields unchanged").
    """

    scalar_changes: list[ScalarChange] = field(default_factory=list)
    named_list_diffs: list[NamedListDiff] = field(default_factory=list)
    opaque_list_changes: list[OpaqueListChange] = field(default_factory=list)
    unchanged: int = 0


_SCALAR_TYPES = (str, int, bool, float, type(None))

# Paths (dotted tails) whose values carry user-facing row data —
# ``sample_rows`` on datatable snapshots, ``chunk_sample`` on
# document snapshots. These always route to the opaque (length-
# only) branch regardless of element shape, so a datatable with a
# column literally named ``name`` can't leak row contents through
# the named-list identity branch.
_ALWAYS_OPAQUE_TAILS = frozenset({"sample_rows", "chunk_sample"})

# Hard cap on recursion depth. Real snapshots are 2-3 levels; a
# hand-edited JSONB with runaway nesting shouldn't crash the
# endpoint with an opaque 500.
_MAX_DEPTH = 20


def _is_scalar(value: Any) -> bool:
    # ``bool`` is a subclass of ``int`` but we include it
    # explicitly so intent is clear.
    return isinstance(value, _SCALAR_TYPES)


def _is_name_keyed_list(value: Any) -> bool:
    """A list qualifies for name-keyed diff if it's non-empty
    and every element is a dict carrying a ``name`` key. Empty
    lists drop to the opaque path so "added one named entry"
    still reads correctly."""
    if not isinstance(value, list) or len(value) == 0:
        return False
    return all(isinstance(el, dict) and "name" in el for el in value)


def _is_empty_list(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 0


def _path_tail(path: str) -> str:
    """Last segment of a dotted path; ``""`` for root."""
    return path.rsplit(".", 1)[-1] if path else ""


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> SnapshotDiff:
    """Produce a :class:`SnapshotDiff` between two snapshot dicts.

    Both inputs are treated as opaque JSON-compatible values.
    Missing keys on one side count as added / removed. Equal
    values increment ``unchanged``.

    Raises :class:`ValueError` if nested recursion exceeds
    ``_MAX_DEPTH`` — corrupt or hand-edited JSONB rather than
    anything a recorder would produce.
    """
    result = SnapshotDiff()
    _diff_into(before or {}, after or {}, "", result, depth=0)
    return result


def _diff_into(
    before: Any,
    after: Any,
    path: str,
    out: SnapshotDiff,
    *,
    depth: int,
) -> None:
    """Recurse through both values, writing changes into ``out``."""
    if depth > _MAX_DEPTH:
        raise ValueError(f"Snapshot diff exceeded max nesting depth at path {path!r}")
    # Both dicts — recurse over union of keys.
    if isinstance(before, dict) and isinstance(after, dict):
        keys = sorted(set(before.keys()) | set(after.keys()))
        for key in keys:
            child_path = f"{path}.{key}" if path else key
            if key not in before:
                # Added key — treat as a scalar "from None to X"
                # so the UI renders a single "added field" line
                # regardless of whether the value itself is a
                # dict or a list. This matches how most operators
                # think about "this field is new".
                out.scalar_changes.append(
                    ScalarChange(path=child_path, before=None, after=after[key])
                )
            elif key not in after:
                out.scalar_changes.append(
                    ScalarChange(path=child_path, before=before[key], after=None)
                )
            else:
                _diff_into(before[key], after[key], child_path, out, depth=depth + 1)
        return

    # Path-level opaque override. Snapshot tails that carry user-
    # facing row data (sample_rows, chunk_sample) stay opaque
    # regardless of shape — preempts a data-leak through the
    # named-list branch if a table column is literally ``name``.
    if _path_tail(path) in _ALWAYS_OPAQUE_TAILS and (
        isinstance(before, list) or isinstance(after, list)
    ):
        if before == after:
            out.unchanged += 1
            return
        out.opaque_list_changes.append(
            OpaqueListChange(
                path=path or "(root)",
                before=list(before) if isinstance(before, list) else [],
                after=list(after) if isinstance(after, list) else [],
            )
        )
        return

    # Name-keyed lists — diff by element name. An empty list on
    # one side can still participate if the other side proves the
    # element shape. This keeps "no inputs" → "one named input"
    # readable as an added item instead of an opaque length-only
    # change.
    if (_is_name_keyed_list(before) or _is_empty_list(before)) and (
        _is_name_keyed_list(after) or _is_empty_list(after)
    ):
        before_by_name = {el["name"]: el for el in before}
        after_by_name = {el["name"]: el for el in after}
        diff = NamedListDiff(path=path)
        for name in sorted(set(before_by_name) | set(after_by_name)):
            old = before_by_name.get(name)
            new = after_by_name.get(name)
            if old is None:
                diff.added.append(ListItemChange(name=name, after=new))
            elif new is None:
                diff.removed.append(ListItemChange(name=name, before=old))
            elif old != new:
                diff.modified.append(ListItemChange(name=name, before=old, after=new))
        if diff.added or diff.removed or diff.modified:
            out.named_list_diffs.append(diff)
        else:
            # All list entries unchanged — count once, not once
            # per element. Avoids inflating the "unchanged"
            # counter for small schema diffs.
            out.unchanged += 1
        return

    # Scalars (including Nones and same-typed primitives).
    if _is_scalar(before) and _is_scalar(after):
        if before == after:
            out.unchanged += 1
        else:
            out.scalar_changes.append(
                ScalarChange(path=path or "(root)", before=before, after=after)
            )
        return

    # Mixed types, or opaque lists (sample_rows / non-name-keyed).
    if before == after:
        out.unchanged += 1
        return
    if isinstance(before, list) and isinstance(after, list):
        out.opaque_list_changes.append(
            OpaqueListChange(
                path=path or "(root)",
                before=list(before),
                after=list(after),
            )
        )
        return
    # Fallback: unequal values of arbitrary types (dict vs scalar,
    # etc.) land as a scalar change so the UI sees one line.
    out.scalar_changes.append(ScalarChange(path=path or "(root)", before=before, after=after))


def diff_to_dict(diff: SnapshotDiff) -> dict[str, Any]:
    """Serialize a :class:`SnapshotDiff` to plain JSON-compatible
    types for the endpoint response."""
    return {
        "scalar_changes": [
            {"path": c.path, "before": c.before, "after": c.after} for c in diff.scalar_changes
        ],
        "named_list_diffs": [
            {
                "path": d.path,
                "added": [{"name": x.name, "after": x.after} for x in d.added],
                "removed": [{"name": x.name, "before": x.before} for x in d.removed],
                "modified": [
                    {"name": x.name, "before": x.before, "after": x.after} for x in d.modified
                ],
            }
            for d in diff.named_list_diffs
        ],
        "opaque_list_changes": [
            {
                "path": c.path,
                "before_length": len(c.before),
                "after_length": len(c.after),
                # Don't serialize the full lists — sample_rows can
                # be up to 1k rows and the UI only needs counts
                # for opaque lists. The full payload is already
                # available via the individual version-detail
                # endpoint if a deep inspection is needed.
            }
            for c in diff.opaque_list_changes
        ],
        "unchanged": diff.unchanged,
    }


__all__ = [
    "ListItemChange",
    "NamedListDiff",
    "OpaqueListChange",
    "ScalarChange",
    "SnapshotDiff",
    "diff_snapshots",
    "diff_to_dict",
]
