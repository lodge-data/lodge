"""Record the ontology types and properties a published app's visitors read.

Every public read is the signed-in handler called with its own arguments
(``api.public_apps.wrapping``). Those arguments name the types the read touches:
``entity_type``, ``related_entity_type``, ``relationship_type`` and their plural
forms, at the top level or inside a request body. They also name the properties
it filters (``prop``, ``related_prop``), sorts (``order_by``) and projects
(``fields``, ``snapshot_fields``). This module turns one call into those names
and refreshes ``public_app_type_reads``.

A consumer app reads the same types on every visit, so a (publication, project,
type, property) is written at most once per ``REFRESH_SECONDS`` by this process.
The write happens once the read has succeeded, outside its read scope, in its
own short transaction on the control pool. A failed write is logged without
failing the read.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import col

from backend.core.db.session import get_control_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.utils.datetime import utc_now
from backend.models.workspaces.app_type_reads import (
    READ_ENTITY_TYPE,
    READ_NAME_MAX_LENGTH,
    READ_RELATIONSHIP_TYPE,
    PublicAppTypeRead,
)

logger = logging.getLogger(__name__)

#: How often one process refreshes the same read row.
REFRESH_SECONDS = 600
#: Throttle entries kept per process before the oldest window is forgotten.
MAX_REMEMBERED = 50_000
#: Most names one call contributes; a read naming more is still recorded up to this.
MAX_NAMES_PER_READ = 64
#: Rows one publication may hold. Visitors choose the names a read carries, so a
#: publication past this only refreshes the reads it already holds.
MAX_ROWS_PER_PUBLICATION = 20_000

#: Argument names that name a type, and the kind of type they name.
_TYPE_ARGUMENTS: dict[str, str] = {
    "entity_type": READ_ENTITY_TYPE,
    "entity_types": READ_ENTITY_TYPE,
    "related_entity_type": READ_ENTITY_TYPE,
    "relationship_type": READ_RELATIONSHIP_TYPE,
    "relationship_types": READ_RELATIONSHIP_TYPE,
}
#: Argument names that name properties of ``entity_type``.
_PROPERTY_ARGUMENTS = ("fields", "snapshot_fields", "prop", "order_by")
#: Argument names that name properties of ``related_entity_type``.
_RELATED_PROPERTY_ARGUMENTS = ("related_prop",)


@dataclass(frozen=True, order=True)
class TypeRead:
    kind: str
    type_name: str
    property_name: str = ""


def _arguments(call: Mapping[str, Any]) -> dict[str, Any]:
    """The call's arguments, with every request body's fields lifted beside them."""
    merged: dict[str, Any] = {}
    for name, value in call.items():
        if isinstance(value, BaseModel):
            for field_name in type(value).model_fields:
                merged.setdefault(field_name, getattr(value, field_name))
        else:
            merged.setdefault(name, value)
    return merged


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            if isinstance(item, str):
                yield item


def _clean(name: str) -> str | None:
    name = name.strip()
    if not name or len(name) > READ_NAME_MAX_LENGTH:
        return None
    return name


def _property_name(argument: str, raw: str) -> str | None:
    """``prop`` is ``key:op[:value]`` and ``order_by`` is ``key[:dir]``; the rest are keys."""
    if argument in ("prop", "related_prop", "order_by"):
        raw = raw.split(":", 1)[0]
    return _clean(raw)


def _properties(
    arguments: Mapping[str, Any], names: Iterable[str], owner: str | None
) -> list[TypeRead]:
    if owner is None:
        return []
    reads = []
    for argument in names:
        for raw in _strings(arguments.get(argument)):
            name = _property_name(argument, raw)
            if name is not None:
                reads.append(TypeRead(READ_ENTITY_TYPE, owner, name))
    return reads


def reads_of_call(call: Mapping[str, Any]) -> list[TypeRead]:
    """The types and properties one public read names, deduplicated and bounded."""
    arguments = _arguments(call)
    reads: list[TypeRead] = []
    for argument, kind in _TYPE_ARGUMENTS.items():
        for raw in _strings(arguments.get(argument)):
            name = _clean(raw)
            if name is not None:
                reads.append(TypeRead(kind, name))
    owner = next((_clean(raw) for raw in _strings(arguments.get("entity_type"))), None)
    related = next((_clean(raw) for raw in _strings(arguments.get("related_entity_type"))), None)
    reads += _properties(arguments, _PROPERTY_ARGUMENTS, owner)
    reads += _properties(arguments, _RELATED_PROPERTY_ARGUMENTS, related)
    return sorted(set(reads))[:MAX_NAMES_PER_READ]


class _RefreshThrottle:
    """Admits each key at most once per ``REFRESH_SECONDS`` in this process."""

    def __init__(self) -> None:
        # Oldest admission first, so the cap evicts the keys least recently written.
        self._written: OrderedDict[tuple[Any, ...], float] = OrderedDict()
        self._lock = threading.Lock()

    def due(self, keys: Iterable[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        now = time.monotonic()
        with self._lock:
            due = [
                key
                for key in keys
                if now - self._written.get(key, -REFRESH_SECONDS) >= REFRESH_SECONDS
            ]
            for key in due:
                self._written[key] = now
                self._written.move_to_end(key)
            while len(self._written) > MAX_REMEMBERED:
                self._written.popitem(last=False)
            return due

    def forget(self, keys: Iterable[tuple[Any, ...]]) -> None:
        with self._lock:
            for key in keys:
                self._written.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._written.clear()


_throttle = _RefreshThrottle()


@dataclass(frozen=True)
class PendingTypeReads:
    """Read rows of one answered read that this process has not refreshed lately."""

    publication_id: uuid.UUID
    tenant_id: uuid.UUID | None
    keys: tuple[tuple[Any, ...], ...]


def pending_type_reads(
    *,
    publication_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    call: Mapping[str, Any],
) -> PendingTypeReads | None:
    """The rows one read should refresh now, or ``None``. In memory only."""
    keys = _throttle.due(
        (publication_id, project_id, read.kind, read.type_name, read.property_name)
        for read in reads_of_call(call)
    )
    if not keys:
        return None
    return PendingTypeReads(publication_id, tenant_id, tuple(keys))


def _upsert(rows: list[dict[str, Any]]) -> Any:
    statement = insert(PublicAppTypeRead).values(rows)
    return statement.on_conflict_do_update(
        index_elements=["publication_id", "read_project_id", "kind", "type_name", "property_name"],
        set_={"last_read_at": statement.excluded.last_read_at},
    )


def _refresh_existing(pending: PendingTypeReads, now: datetime) -> Any:
    read = PublicAppTypeRead
    return (
        sa.update(read)
        .where(
            col(read.publication_id) == pending.publication_id,
            sa.tuple_(
                col(read.read_project_id),
                col(read.kind),
                col(read.type_name),
                col(read.property_name),
            ).in_([key[1:] for key in pending.keys]),
        )
        .values(last_read_at=now)
    )


def write_type_reads(pending: PendingTypeReads) -> None:
    """Refresh ``pending``'s rows. A failed write is logged, never raised: the read succeeded."""
    now = utc_now()
    rows = [
        {
            "id": uuid.uuid4(),
            "tenant_id": pending.tenant_id,
            "publication_id": publication_id,
            "read_project_id": project_id,
            "kind": kind,
            "type_name": type_name,
            "property_name": property_name,
            "first_read_at": now,
            "last_read_at": now,
        }
        for publication_id, project_id, kind, type_name, property_name in pending.keys
    ]
    try:
        with tenant_scope(pending.tenant_id), get_control_session() as session:
            stored = session.scalar(
                sa.select(sa.func.count()).where(
                    col(PublicAppTypeRead.publication_id) == pending.publication_id
                )
            )
            if (stored or 0) + len(rows) > MAX_ROWS_PER_PUBLICATION:
                session.execute(_refresh_existing(pending, now))
                logger.warning(
                    "public app type reads at capacity; only known reads refreshed",
                    extra={"publication_id": str(pending.publication_id), "stored": stored},
                )
            else:
                session.execute(_upsert(rows))
            session.commit()
    except SQLAlchemyError:
        # Forgotten, so the next read of these types retries the write.
        _throttle.forget(pending.keys)
        logger.warning(
            "public app type reads not recorded",
            extra={"publication_id": str(pending.publication_id), "rows": len(rows)},
            exc_info=True,
        )


def reset_throttle() -> None:
    """Forget every refresh this process made (tests)."""
    _throttle.clear()


__all__ = [
    "MAX_NAMES_PER_READ",
    "MAX_ROWS_PER_PUBLICATION",
    "REFRESH_SECONDS",
    "PendingTypeReads",
    "TypeRead",
    "pending_type_reads",
    "reads_of_call",
    "reset_throttle",
    "write_type_reads",
]
