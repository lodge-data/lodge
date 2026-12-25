"""Advisory hints: a text property that names another record is probably a link.

An agent that writes ``"employer": "Acme Corp"`` onto a person, while Acme Corp
is an organization in the same project, has written an association as text.
The write is accepted unchanged; the response carries a hint suggesting a
dated relationship instead.

One query per write batch, answered by the existing
``ix_entities_active_type_normalized_name`` index: the match is on the
whitespace-collapsed, lowercased canonical name (the identity-resolution
normalization) of live entities whose type is registered on the project, or
on an entity id. Only string values between 1 and 512 characters are
candidates, so the probe is bounded by the size of the write.

A hint discloses that a record exists, so the probe runs on the caller's
governed session: row-level security withholds every record the caller may not
read. A hint delivered for a non-read operation (an agent context) also drops
records that operation refuses, in one batched probe.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import literal_column, or_, select
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_names import entity_has_name
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation

#: Bound this advisory preview; query_entities remains the complete read path.
MAX_HINT_MATCHES = 1000
_MAX_NAME_LENGTH = 512
# Mirrors the indexed expression exactly (migration 0290); the planner only
# uses the index for this spelling.
_NORMALIZED_NAME: ColumnElement[str] = literal_column(
    "(nullif(lower(regexp_replace(trim(entities.canonical_name), '\\s+', ' ', 'g')), ''))"
)
# PostgreSQL's ``\s`` class and ``trim()`` default (spaces only), in Python.
_PG_WHITESPACE = re.compile(r"[ \t\n\r\f\v]+")


@dataclass(frozen=True)
class HintSource:
    """One written entity and the properties the write carried for it."""

    entity_id: uuid.UUID
    canonical_name: str
    properties: Mapping[str, Any]


def normalize_name(value: str) -> str:
    return _PG_WHITESPACE.sub(" ", value.strip(" ")).lower()


def relationship_hints(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    sources: Sequence[HintSource],
    operation: AccessOperation = "read",
    relationship_tool: str = "create_relationship",
) -> list[dict[str, Any]]:
    """Hints for string property values that name another entity in the project.

    ``session`` must be the caller's governed session; ``operation`` is the
    disclosure the hints make (``"agent"`` for an agent's tool result).
    """

    candidates = _candidates(sources)
    if not candidates:
        return []
    names = {key for (_, _, kind, key) in candidates if kind == "name"}
    ids = {uuid.UUID(key) for (_, _, kind, key) in candidates if kind == "id"}
    matches = _matching_entities(
        session, project_id=project_id, tenant_id=tenant_id, names=names, ids=ids
    )
    readable = _admitted(session, matches, project_id, operation)
    by_name: dict[str, list[dict[str, Any]]] = {}
    by_id: dict[str, dict[str, Any]] = {}
    for entity_id, entity_type, canonical_name, normalized in readable:
        row = {
            "entity_id": str(entity_id),
            "entity_type": entity_type,
            "canonical_name": canonical_name,
        }
        by_id[str(entity_id)] = row
        if normalized:
            by_name.setdefault(normalized, []).append(row)
    hints: list[dict[str, Any]] = []
    for (entity_id, prop, kind, key), value in candidates.items():
        found = [by_id[key]] if kind == "id" and key in by_id else by_name.get(key, [])
        # A record never links to itself; other records in the same write can.
        found = [row for row in found if row["entity_id"] != str(entity_id)]
        if found:
            hints.append(_hint(entity_id, prop, value, found, relationship_tool))
    return hints


def _candidates(
    sources: Sequence[HintSource],
) -> dict[tuple[uuid.UUID, str, str, str], str]:
    """``(entity_id, property, 'name'|'id', match key) -> original value``."""

    out: dict[tuple[uuid.UUID, str, str, str], str] = {}
    for source in sources:
        own = normalize_name(source.canonical_name)
        for prop, raw in source.properties.items():
            for value in _string_values(raw):
                text = value.strip()
                if not text or len(text) > _MAX_NAME_LENGTH:
                    continue
                try:
                    out[(source.entity_id, str(prop), "id", str(uuid.UUID(text)))] = text
                    continue
                except ValueError:
                    pass
                key = normalize_name(text)
                if key and key != own:
                    out[(source.entity_id, str(prop), "name", key)] = text
    return out


def _string_values(raw: Any) -> Iterable[str]:
    """Strings in a flat value, a dated value, or a list of dated values."""

    if isinstance(raw, str):
        yield raw
    elif isinstance(raw, dict) and isinstance(raw.get("value"), str):
        yield raw["value"]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("value"), str):
                yield item["value"]


def _matching_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    names: set[str],
    ids: set[uuid.UUID],
) -> list[tuple[uuid.UUID, str, str, str | None]]:
    arms: list[Any] = []
    if names:
        arms.append(entity_has_name(project_id, tenant_id, names))
    if ids:
        arms.append(col(Entity.id).in_(sorted(ids)))
    statement = (
        select(
            col(Entity.id),
            col(Entity.entity_type),
            col(Entity.canonical_name),
            _NORMALIZED_NAME,
        )
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.archived_at).is_(None))
        .where(branch_scope_clause(Entity))
        .where(or_(*arms))
        .limit(MAX_HINT_MATCHES)
    )
    statement = (
        statement.where(col(Entity.tenant_id).is_(None))
        if tenant_id is None
        else statement.where(col(Entity.tenant_id) == tenant_id)
    )
    return [tuple(row) for row in session.execute(statement).all()]  # type: ignore[misc]


def _admitted(
    session: Session,
    matches: list[tuple[uuid.UUID, str, str, str | None]],
    project_id: uuid.UUID,
    operation: AccessOperation,
) -> list[tuple[uuid.UUID, str, str, str | None]]:
    """Matches the operation admits; row-level security already removed unreadable ones."""

    if not matches or not required_operations(operation):
        return matches
    denied = operation_denials(
        session, project_id, AssetKind.ENTITY, [row[0] for row in matches], operation
    )
    return [row for row in matches if "" not in denied.get(row[0], frozenset())]


def _hint(
    entity_id: uuid.UUID,
    prop: str,
    value: str,
    matches: list[dict[str, Any]],
    relationship_tool: str,
) -> dict[str, Any]:
    first = matches[0]
    named = f"existing {first['entity_type']} {first['canonical_name']!r} ({first['entity_id']})"
    if len(matches) > 1:
        named += f" and {len(matches) - 1} other record(s) with the same name"
    return {
        "kind": "relationship_suggestion",
        "entity_id": str(entity_id),
        "property_name": prop,
        "value": value,
        "matches": matches,
        "message": (
            f"{prop!r} holds {value!r}, which names {named}. If this is a link to that "
            f"record rather than text, record it as a relationship with {relationship_tool} "
            "(from_entity_id, to_entity_id, relationship_type, valid_from, valid_to), using "
            "the dates the source gives. Matching records are a preview of up to "
            f"{MAX_HINT_MATCHES}; use query_entities to inspect all matching visible records."
        ),
    }


__all__ = ["HintSource", "relationship_hints"]
