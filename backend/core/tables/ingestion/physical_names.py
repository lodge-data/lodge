"""Allocate collision-free physical names for DataTables.

A physical name is derived from the display name so it stays readable, but
display names are not unique: two uploads, a transform and an upload, or a
branch copy of a long name can all derive the same string. ``pg_table_name``
is globally unique and the legacy transform paths create and drop relations
by that name, so every writer must take its name from here rather than use
the derived name directly.
"""

from __future__ import annotations

import re
import secrets
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.tables.data_tables import DataTable

_SUFFIX_RE = re.compile(r"[0-9a-f]{8}")
_ALLOCATION_ATTEMPTS = 16


def allocate_data_table_name(
    session: Session,
    project_id: uuid.UUID,
    name: str,
    *,
    owner: DataTable | None = None,
) -> str:
    """Return a physical name for ``name`` that no other table holds.

    ``owner`` is the table being rewritten, if any. Its current name is kept
    when it already derives from ``name`` (with or without an allocated
    suffix), so a re-run neither renames nor churns its relation. Any other
    DataTable row or existing relation with the derived name forces a random
    suffix, which makes the result safe to create and, for the owner, to drop.
    """

    base = build_data_table_name(project_id, name)
    if owner is not None and _derives_from(owner.pg_table_name, project_id, name, base):
        return owner.pg_table_name
    _serialize_allocations(session, base)
    candidate = base
    for _attempt in range(_ALLOCATION_ATTEMPTS):
        if not _name_in_use(session, candidate):
            return candidate
        candidate = build_data_table_name(project_id, name, suffix=secrets.token_hex(4))
    raise RuntimeError(f"could not allocate a free physical table name for {name!r}")


def _serialize_allocations(session: Session, base: str) -> None:
    """Hold a transaction lock on ``base`` until the caller's insert commits.

    Checking for a free name and inserting the row are separate statements.
    Without the lock, two concurrent writers of the same display name both
    see ``base`` free and the second fails on the unique ``pg_table_name``;
    with it, the second waits, then sees the first's row and takes a suffix.
    """

    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"lodge.data_table_name:{base}"},
    )


def _derives_from(current: str, project_id: uuid.UUID, name: str, base: str) -> bool:
    if current == base:
        return True
    suffix = current[-8:]
    return bool(_SUFFIX_RE.fullmatch(suffix)) and current == build_data_table_name(
        project_id, name, suffix=suffix
    )


def _name_in_use(session: Session, name: str) -> bool:
    """Whether any DataTable row, in any tenant or branch, or relation has ``name``.

    Raw SQL on purpose: the uniqueness of ``pg_table_name`` is global, so the
    branch and tenant scope hooks that rewrite ORM selects must not hide a
    holder of the name.
    """

    held = session.execute(
        text("SELECT 1 FROM data_tables WHERE pg_table_name = :name LIMIT 1"),
        {"name": name},
    ).first()
    if held is not None:
        return True
    if session.get_bind().dialect.name != "postgresql":
        return False
    return (
        session.execute(
            text("SELECT to_regclass(format('%I', CAST(:name AS text))) IS NOT NULL"),
            {"name": name},
        ).scalar_one()
        is True
    )


__all__ = ["allocate_data_table_name"]
