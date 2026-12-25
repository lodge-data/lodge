"""The ``embed`` operation on reads served through a published app or an embed.

A public read is a release outside the project, so it requires ``embed`` in
addition to whatever the handler's own read requires. Every helper here is a
no-op outside :func:`~backend.modules.permissions.disclosure.public_disclosure`,
so the signed-in handlers that public apps re-serve call them unconditionally.

Each helper makes one batched ``denied_operations`` call per record kind and
response. Whole-target refusals remove the record; field refusals remove the
field's value. Callers compute counts and totals after this filter, and treat a
withheld record exactly like a missing one.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any, TypeVar

from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.disclosure import is_public_disclosure

T = TypeVar("T")


def public_embed_denials(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, frozenset[str]]:
    """Embed refusals for ``ids``; empty outside public disclosure.

    The empty field name means the whole record.
    """
    if not is_public_disclosure():
        return {}
    unique = list(dict.fromkeys(ids))
    if not unique:
        return {}
    return denied_operations(session, project_id, kind, unique, "embed")


def public_embed_hidden(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """Records a public read must leave out entirely."""
    return {
        target
        for target, names in public_embed_denials(session, project_id, kind, ids).items()
        if "" in names
    }


def filter_public_records(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    items: list[T],
    key: Callable[[T], uuid.UUID | None],
) -> list[T]:
    """``items`` without the ones whose record a public read must leave out."""
    if not is_public_disclosure() or not items:
        return items
    ids = [identifier for identifier in (key(item) for item in items) if identifier is not None]
    hidden = public_embed_hidden(session, project_id, kind, ids)
    if not hidden:
        return items
    return [item for item in items if key(item) not in hidden]


def redact_public_fields(
    properties: Mapping[str, Any] | None, withheld: frozenset[str]
) -> dict[str, Any]:
    """``properties`` without the fields embed refuses."""
    if not properties:
        return {}
    if not withheld:
        return dict(properties)
    return {name: value for name, value in properties.items() if name not in withheld}


__all__ = [
    "filter_public_records",
    "public_embed_denials",
    "public_embed_hidden",
    "redact_public_fields",
]
