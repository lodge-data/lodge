"""What one reader may see of a data table's rows and columns.

Rows carry an access tuple id in the ``__lodge_access_tuple`` system column. A
row with no tuple is open. Any other row is visible only when its tuple is in the
reader's visible set, which the database already computes for row-level
security (``principal_visible_tuples``). Columns carry marking requirements in
the table schema (``access_markings``) and are visible only to readers cleared
for every marking.

A scope is either a viewer's, built from that viewer's visible tuples and
clearances, or the system scope that reviewed worker jobs read under. Only
``resolve`` can produce the system scope.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ACCESS_SOURCES_COLUMN,
    INTERNAL_ACCESS_TUPLE_COLUMN,
)

if TYPE_CHECKING:
    import pyarrow as pa

ACCESS_TUPLE_COLUMN = INTERNAL_ACCESS_TUPLE_COLUMN
_COLUMN_MARKINGS_KEY = "access_markings"


class FileDisposition(str, Enum):
    """How a stored file relates to one reader, decided from its summary alone."""

    ALL_VISIBLE = "all_visible"
    NONE_VISIBLE = "none_visible"
    MIXED = "mixed"


def _text(value: uuid.UUID | str) -> str:
    return str(value).lower()


@dataclass(frozen=True)
class TableAccessScope:
    """Constructed with :meth:`viewer`; the system scope comes from ``resolve``."""

    kind: Literal["system", "viewer"]
    visible_tuples: frozenset[str] = frozenset()
    cleared_markings: frozenset[str] = frozenset()
    _value_set: Any = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.kind == "viewer":
            import pyarrow as pa

            object.__setattr__(
                self, "_value_set", pa.array(sorted(self.visible_tuples), type=pa.string())
            )

    @classmethod
    def viewer(
        cls,
        visible_tuples: Iterable[uuid.UUID | str],
        cleared_markings: Iterable[uuid.UUID | str] = (),
    ) -> TableAccessScope:
        return cls(
            "viewer",
            frozenset(_text(value) for value in visible_tuples),
            frozenset(_text(value) for value in cleared_markings),
        )

    @property
    def unrestricted(self) -> bool:
        return self.kind == "system"

    def sees_tuple(self, tuple_id: uuid.UUID | str | None) -> bool:
        return self.unrestricted or tuple_id is None or _text(tuple_id) in self.visible_tuples

    def row_mask(self, column: "pa.Array | pa.ChunkedArray") -> "pa.Array | pa.ChunkedArray":
        """True for rows with no tuple or a visible tuple; computed in Arrow."""
        import pyarrow as pa
        import pyarrow.compute as _compute

        pc: Any = _compute

        if pa.types.is_null(column.type):
            return pc.is_null(column)
        if not pa.types.is_string(column.type):
            column = column.cast(pa.string())
        return pc.or_(pc.is_null(column), pc.is_in(column, value_set=self._value_set))

    def govern_rows(self, table: "pa.Table", *, keep_tuple_column: bool = False) -> "pa.Table":
        """Drop rows the reader may not see, and the tuple column unless kept.

        Tables without the column are returned unchanged: their rows are open.
        """
        import pyarrow.compute as _compute

        pc: Any = _compute

        if self.unrestricted:
            return table
        if ACCESS_TUPLE_COLUMN in table.column_names:
            mask = self.row_mask(table.column(ACCESS_TUPLE_COLUMN))
            if not pc.all(mask).as_py():
                table = table.filter(mask)
        hidden = [
            name
            for name in (ACCESS_TUPLE_COLUMN, INTERNAL_ACCESS_SOURCES_COLUMN)
            if name in table.column_names
        ]
        return table if keep_tuple_column else table.drop_columns(hidden)

    def disposition(self, tuples: frozenset[str] | None, has_open_rows: bool) -> FileDisposition:
        """Classify a file from its summary; ``tuples=None`` means unknown."""
        if self.unrestricted:
            return FileDisposition.ALL_VISIBLE
        if tuples is None:
            return FileDisposition.MIXED
        visible = tuples & self.visible_tuples
        if visible == tuples:
            return FileDisposition.ALL_VISIBLE
        if not visible and not has_open_rows:
            return FileDisposition.NONE_VISIBLE
        return FileDisposition.MIXED

    def hidden_columns(self, columns: Iterable[Mapping[str, Any]] | None) -> frozenset[str]:
        """Case-folded names of columns whose markings the reader lacks."""
        if self.unrestricted:
            return frozenset()
        return frozenset(
            name.casefold()
            for name, required in column_requirements(columns).items()
            if not required <= self.cleared_markings
        )

    def visible_column_defs(
        self, columns: Iterable[Mapping[str, Any]] | None
    ) -> list[dict[str, Any]]:
        """Schema entries for the columns the reader may see."""
        hidden = self.hidden_columns(columns)
        return [
            dict(column)
            for column in columns or ()
            if str(column.get("name", "")).casefold() not in hidden
        ]

    def govern_columns(self, table: "pa.Table", hidden: frozenset[str]) -> "pa.Table":
        if not hidden:
            return table
        drop = [name for name in table.column_names if name.casefold() in hidden]
        return table.drop_columns(drop) if drop else table


def column_requirements(
    columns: Iterable[Mapping[str, Any]] | None,
) -> dict[str, frozenset[str]]:
    """Marking requirements by column name, from the table schema."""
    result: dict[str, frozenset[str]] = {}
    for column in columns or ():
        markings = column.get(_COLUMN_MARKINGS_KEY)
        if markings and column.get("name"):
            result[str(column["name"])] = frozenset(_text(marking) for marking in markings)
    return result
