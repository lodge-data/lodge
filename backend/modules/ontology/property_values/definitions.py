"""A project's live canonical property definitions, read narrowly and cached.

Every ontology read that parses, orders or filters by a property needs the
project's definitions: a name to value-type map and the enum and alias tables
that canonicalize values. A large project holds thousands of them. Loading the
ORM rows cost about a second on a cold process and about as much again whenever
the garbage collector met the thousands of instances, so the read path asks for
four columns and gets back immutable :class:`PropertyDefinition` values.

Process cache
-------------
The result is kept per ``(tenant, project, branch scope, caller tenant)`` and is
valid exactly as long as the project's data version is the one it was read at.
The version is ``(max(id), count(*))`` over the project's ``read_cache_changes``
rows (see ``read_cache/fence.py``): statement triggers on
``ontology_property_definitions`` and ``project_branch_changes`` append a row for
every committed write, in whichever API process it ran, so one cheap indexed
probe per lookup keeps every process correct without a time-to-live.

Three rules keep a hit honest:

* the probe runs before the load, so a write that commits in between leaves the
  stored version older than the stored data and the next lookup reloads;
* a transaction that has itself written a versioned table never reads or stores
  the cache: its writes are visible to it alone and share one log row with the
  writes still to come;
* a database without the version triggers is never cached.

The branch overlay and tenant row-level security are applied by the statement
itself (the ambient select hook and Postgres), and both identities are part of
the key, so one scope's rows are never served to another.
"""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.modules.ontology.read_cache.fence import triggers_installed

#: Distinct (tenant, project, branch, caller tenant) scopes held per process.
_MAX_SCOPES = 256


@dataclass(frozen=True)
class PropertyDefinition:
    """The part of a canonical definition that typing and filtering read."""

    name: str
    value_type: str
    enum_values: tuple[str, ...]
    value_aliases: Mapping[str, Any]

    @classmethod
    def from_columns(
        cls,
        *,
        name: str,
        value_type: str,
        enum_values: list[str] | None,
        value_aliases: dict[str, Any] | None,
    ) -> "PropertyDefinition":
        return cls(
            name=name,
            value_type=value_type,
            enum_values=tuple(enum_values or ()),
            value_aliases=MappingProxyType(dict(value_aliases or {})),
        )

    @classmethod
    def from_row(cls, row: OntologyPropertyDefinition) -> "PropertyDefinition":
        return cls.from_columns(
            name=row.name,
            value_type=row.value_type,
            enum_values=row.enum_values,
            value_aliases=row.value_aliases,
        )


_VERSION_PROBE = text(
    """
    SELECT coalesce(max(id), 0) AS top, count(*) AS changes,
      EXISTS (
        SELECT 1 FROM read_cache_changes
        WHERE project_id = :project_id
          AND xact_id = (pg_current_xact_id_if_assigned()::text)::bigint
      ) AS own_writes,
      coalesce(current_setting('lodge.tenant_id', true), '') AS caller_tenant
    FROM read_cache_changes WHERE project_id = :project_id
    """
)

_Key = tuple[uuid.UUID | None, uuid.UUID, uuid.UUID | None, str]
_Entry = tuple[tuple[int, int], Mapping[str, PropertyDefinition]]

_cache: OrderedDict[_Key, _Entry] = OrderedDict()
_lock = threading.Lock()


def clear_property_definition_cache() -> None:
    with _lock:
        _cache.clear()


def _load(
    session: Session, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID
) -> dict[str, PropertyDefinition]:
    # Instrumented columns, not rows: the ambient branch-scope select hook keys
    # on the entity of each column, so the overlay still applies and no ORM
    # instance is built.
    stmt = (
        select(
            col(OntologyPropertyDefinition.name),
            col(OntologyPropertyDefinition.value_type),
            col(OntologyPropertyDefinition.enum_values),
            col(OntologyPropertyDefinition.value_aliases),
        )
        .where(col(OntologyPropertyDefinition.project_id) == project_id)
        .where(col(OntologyPropertyDefinition.deprecated_at).is_(None))
    )
    if tenant_id is None:
        stmt = stmt.where(col(OntologyPropertyDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyPropertyDefinition.tenant_id) == tenant_id)
    return {
        name: PropertyDefinition.from_columns(
            name=name, value_type=value_type, enum_values=enum_values, value_aliases=value_aliases
        )
        for name, value_type, enum_values, value_aliases in session.execute(stmt)
    }


def property_definitions_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, PropertyDefinition]:
    """Live canonical definitions keyed by name (deprecated rows excluded).

    The returned dict is the caller's own; the definitions in it are immutable.
    """

    if not triggers_installed(session):
        return _load(session, tenant_id=tenant_id, project_id=project_id)
    probe = session.execute(_VERSION_PROBE, {"project_id": project_id}).one()
    if probe.own_writes:
        return _load(session, tenant_id=tenant_id, project_id=project_id)
    key: _Key = (tenant_id, project_id, current_project_branch_id(), probe.caller_tenant)
    version = (int(probe.top), int(probe.changes))
    with _lock:
        entry = _cache.get(key)
        if entry is not None and entry[0] == version:
            _cache.move_to_end(key)
            return dict(entry[1])
    loaded = _load(session, tenant_id=tenant_id, project_id=project_id)
    with _lock:
        _cache[key] = (version, loaded)
        _cache.move_to_end(key)
        while len(_cache) > _MAX_SCOPES:
            _cache.popitem(last=False)
    return dict(loaded)


__all__ = [
    "PropertyDefinition",
    "clear_property_definition_cache",
    "property_definitions_for_project",
]
