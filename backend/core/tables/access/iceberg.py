"""Express a reader's row and column rules as an Iceberg scan.

The row predicate is pushed into the scan, so file and row-group pruning and
the engine's own filtering do the work instead of per-row Python.
"""

from __future__ import annotations

from typing import Any

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN


def governed_scan_options(table: Any, governor: ReadGovernor) -> dict[str, Any]:
    """``row_filter`` and ``selected_fields`` for ``table.scan`` under ``governor``.

    A table that has no tuple column has only open rows, so it gets no filter.
    The tuple column and hidden columns are never selected for a viewer; the
    system scope reads every column.
    """
    if governor.unrestricted:
        return {}
    from pyiceberg.expressions import In, IsNull, Or, Reference

    names = [field.name for field in table.schema().fields]
    options: dict[str, Any] = {}
    if ACCESS_TUPLE_COLUMN in names:
        visible = sorted(governor.scope.visible_tuples)
        # PyIceberg builds predicates through __new__ overloads that its stubs
        # do not describe.
        open_rows = IsNull(Reference(ACCESS_TUPLE_COLUMN))  # type: ignore[call-arg]
        options["row_filter"] = (
            Or(open_rows, In(Reference(ACCESS_TUPLE_COLUMN), visible))  # type: ignore[call-arg, arg-type]
            if visible
            else open_rows
        )
    selected = governor.visible_columns(names)
    if len(selected) != len(names):
        options["selected_fields"] = tuple(selected)
    return options
