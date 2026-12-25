"""Stable fingerprints for branch-owned ORM records."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import inspect

from backend.core.ontology.branch_visibility import BRANCH_COLUMN, is_main_owned
from backend.core.project_branches.contract_tables import LAYERED_TABLES, MAIN_NAMESPACE_ID


def _fingerprint_value(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return {"sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)}
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _fingerprint_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_fingerprint_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


#: Columns identifying *which copy* a row is rather than what it says. A
#: branch working copy and its Main original necessarily differ here, so a
#: three-way merge compares everything except these.
IDENTITY_COLUMNS = frozenset({"id", "project_branch_id", "created_at", "updated_at"})

#: Columns that place a row inside a tenant and project. A copy-on-write clone
#: must carry them (the working copy belongs to the same tenant and project as
#: its Main original), but no merge algorithm may ever *compute* them: a
#: field-by-field replay that treats tenant_id as ordinary content would write
#: whatever the other side happens to hold, turning a data-merge bug into a
#: cross-tenant write. They are excluded from any automated column merge and
#: must stay that way.
SCOPE_COLUMNS = frozenset({"tenant_id", "project_id"})

#: What a three-way column merge must leave alone entirely.
UNMERGEABLE_COLUMNS = IDENTITY_COLUMNS | SCOPE_COLUMNS

#: Columns a materialization stamps on every row it writes: the projection run
#: and source materialization that produced the row, and where its output
#: landed. A rerun that writes identical content restamps them, so they record
#: when a row was last produced, not what it says. Whether Main moved under a
#: branch edit is decided without them; the merge keeps Main's stamp unless the
#: branch restamped the row itself (``merge_layered_recheck``).
RUN_PROVENANCE_COLUMNS = frozenset(
    {"projection_run_id", "source_materialization_id", "output_locator"}
)


def scoped_object_snapshot(row: Any) -> dict[str, Any]:
    """The durable column values of one branch-owned ORM record.

    Exactly what ``scoped_object_fingerprint`` hashes. Recorded at
    copy-on-write time so a later rebase can tell which fields the *branch*
    changed apart from which fields *Main* changed. Without the base, "these
    two rows differ" is all that can be said, and every rebase becomes a guess
    about whose version to keep.

    A Main-owned row is snapshotted with the label an unlabelled Main row
    carries (``project_branch_id`` None, a namespace column at
    ``MAIN_NAMESPACE_ID``), so its fingerprint does not depend on whether it is
    still labelled with a member branch or already compacted to NULL. Every
    fingerprint taken of an unlabelled row is unchanged by this. A branch-owned
    row keeps its label. A member row without a session cannot be proved Main
    and keeps its raw label; the write guards refuse such rows anyway.
    """

    state = inspect(row)
    snapshot = {
        attribute.key: _fingerprint_value(getattr(row, attribute.key))
        for attribute in state.mapper.column_attrs
        if attribute.key not in {"created_at", "updated_at"}
    }
    if snapshot.get(BRANCH_COLUMN) is not None and is_main_owned(row):
        snapshot[BRANCH_COLUMN] = None
        spec = LAYERED_TABLES.get(getattr(row, "__tablename__", ""))
        if spec is not None and spec.namespace_column in snapshot:
            snapshot[spec.namespace_column] = str(MAIN_NAMESPACE_ID)
    return snapshot


def snapshot_fingerprint(snapshot: dict[str, Any]) -> str:
    """Hash a snapshot already taken, so a caller holding one need not walk the row again."""

    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def scoped_object_fingerprint(row: Any) -> str:
    """Hash the durable columns of one branch-owned ORM record."""

    return snapshot_fingerprint(scoped_object_snapshot(row))


def _content_fingerprint(snapshot: Mapping[str, Any]) -> str:
    return snapshot_fingerprint(
        {key: value for key, value in snapshot.items() if key not in RUN_PROVENANCE_COLUMNS}
    )


def main_matches_branch_point(main_snapshot: Mapping[str, Any], details: Mapping[str, Any]) -> bool:
    """Whether Main (its ``scoped_object_snapshot``) still says what it said at the fork.

    Compared on content: a materialization that rewrote the row with identical
    values and a new run stamp has not moved it. The recorded
    ``base_snapshot`` is what makes that comparison possible; a ledger row with
    only ``base_fingerprint`` can be compared on the whole row alone. The
    stored fingerprint is never recomputed, so branch points recorded before
    this rule keep comparing exactly as they did.
    """

    expected = details.get("base_fingerprint")
    if expected and snapshot_fingerprint(dict(main_snapshot)) == expected:
        return True
    base = details.get("base_snapshot")
    return isinstance(base, dict) and _content_fingerprint(main_snapshot) == _content_fingerprint(
        base
    )


def branch_point_details(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The change-ledger ``details`` recording the Main state an edit starts from.

    The only writer of ``base_fingerprint`` and ``base_snapshot``. Rebase
    replays an edit field by field against ``base_snapshot``; a fingerprint
    alone can say that Main moved but not which side changed a field, so a
    ledger row carrying one without the other is unrebaseable.
    """

    return {"base_fingerprint": snapshot_fingerprint(snapshot), "base_snapshot": snapshot}


def fork_point_details(main_row: Any) -> dict[str, Any]:
    """``branch_point_details`` for the Main row a branch working copy forks."""

    return branch_point_details(scoped_object_snapshot(main_row))


__all__ = [
    "IDENTITY_COLUMNS",
    "RUN_PROVENANCE_COLUMNS",
    "SCOPE_COLUMNS",
    "UNMERGEABLE_COLUMNS",
    "branch_point_details",
    "fork_point_details",
    "main_matches_branch_point",
    "scoped_object_fingerprint",
    "scoped_object_snapshot",
    "snapshot_fingerprint",
]
