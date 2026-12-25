"""Schema snapshot diff helpers.

Turns a pair of snapshots into ``{added, removed, changed}``
column lists — the shape the history viewer renders as chips and
the drift detector consumes to fire alerts.

Column equality follows the same rules as
:func:`columns_equal` in the service module: name + type, extra
keys ignored, order preserved by the user (so a reorder counts as
"changed position" not as add+remove).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SchemaDiff:
    added: list[dict[str, Any]] = field(default_factory=list)
    removed: list[dict[str, Any]] = field(default_factory=list)
    # Columns whose name survived but type changed.
    type_changed: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.added and not self.removed and not self.type_changed


def _by_name(columns: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for c in columns or []:
        if not isinstance(c, dict):
            continue
        name = c.get("name")
        if isinstance(name, str):
            out[name] = {"name": name, "type": c.get("type")}
    return out


def diff_schemas(
    before: list[dict[str, Any]] | None,
    after: list[dict[str, Any]] | None,
) -> SchemaDiff:
    """Compute ``after - before``.

    ``before=None`` treats everything in ``after`` as added — the
    right shape for the zero-point snapshot (first-ever capture).
    """
    b_map = _by_name(before or [])
    a_map = _by_name(after or [])

    added = [col for name, col in a_map.items() if name not in b_map]
    removed = [col for name, col in b_map.items() if name not in a_map]
    type_changed: list[dict[str, Any]] = []
    for name, new_col in a_map.items():
        old_col = b_map.get(name)
        if old_col is None:
            continue
        if old_col.get("type") != new_col.get("type"):
            type_changed.append(
                {
                    "name": name,
                    "from_type": old_col.get("type"),
                    "to_type": new_col.get("type"),
                }
            )
    return SchemaDiff(
        added=added,
        removed=removed,
        type_changed=type_changed,
    )
