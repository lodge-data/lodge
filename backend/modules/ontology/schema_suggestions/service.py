"""Ontology-aware autocomplete for transforms.

The SQL/Python transform editor needs
ontology-side autocomplete: when an author types ``person.``, the
editor should suggest the declared properties of the ``person``
entity type. When they type a relationship-type filter, the
editor should suggest known relationship type names. This module
ships the backend service that the editor (and future LSP-style
surfaces) call.

Three suggestion kinds:

  - ``KIND_ENTITY_TYPE``  → entity type names (for "give me a
    list of types I can filter on")
  - ``KIND_RELATIONSHIP_TYPE`` → relationship type names
  - ``KIND_PROPERTY``    → property names declared on a
    SPECIFIC entity type (caller passes ``entity_type``)

Match semantics: case-insensitive prefix match against the
canonical ``name``; ties broken by display_name. Empty ``q``
returns the first ``limit`` rows in alphabetical order — useful
for "show all" dropdowns.

Ranking (deterministic):
  1. Active rows before deprecated rows. Deprecated types still
     match (admins migrating off may need to know they exist),
     but they sink to the bottom.
  2. Within each tier, name-alphabetical.

Project scope: every query passes through ``project_id`` after the
caller proves project access. Cross-project suggestions are impossible
by construction — same anti-enumeration story as the rest of the
ontology surface.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.modules.ontology.migration import TypeNotFoundError

logger = logging.getLogger(__name__)


# Suggestion kind identifiers. Pin as constants so callers (the
# admin endpoint, future transform-editor RPC) compare against
# stable values rather than free-form strings.
KIND_ENTITY_TYPE = "entity_type"
KIND_RELATIONSHIP_TYPE = "relationship_type"
KIND_PROPERTY = "property"
KINDS = frozenset({KIND_ENTITY_TYPE, KIND_RELATIONSHIP_TYPE, KIND_PROPERTY})


# Hard cap on result count regardless of caller-supplied limit.
# Editor autocomplete tooling shows ~20 rows; even at 200 the
# UX is degraded, but the ceiling exists to prevent a malicious
# caller from forcing a full library walk.
_MAX_LIMIT = 200


class UnknownKindError(ValueError):
    """Raised when ``kind`` isn't one of :data:`KINDS`. The
    endpoint maps this to 422."""


class MissingEntityTypeError(ValueError):
    """Raised when ``KIND_PROPERTY`` is requested without an
    ``entity_type`` argument. The property suggestion path is
    type-scoped — global property listing is intentionally not
    supported (would mix `email` from `person` with `email` from
    `organization` with no source attribution)."""


@dataclass(frozen=True)
class Suggestion:
    """One autocomplete row.

    ``name`` is the stable identifier the editor inserts;
    ``display_name`` and ``description`` are for the dropdown
    UI. ``deprecated`` lets the editor render a strikethrough or
    badge so admins know they're picking a name that's on its
    way out. ``extra`` carries kind-specific metadata: for
    properties it includes ``type``, ``required``, and
    (when present) ``enum_values`` so the editor can format
    inline hints without a second round-trip."""

    name: str
    display_name: str
    description: Optional[str]
    deprecated: bool
    extra: dict


def suggest(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    kind: str,
    q: Optional[str] = None,
    entity_type: Optional[str] = None,
    limit: int = 20,
) -> list[Suggestion]:
    """Return autocomplete suggestions ranked for the editor.

    Empty ``q`` (or whitespace-only) returns the first ``limit``
    rows alphabetical. Otherwise prefix-matches case-insensitive.

    ``KIND_PROPERTY`` requires ``entity_type``; the function
    returns the type's declared properties, filtered by ``q``
    against the property name. Properties don't carry their own
    deprecation flag (deprecation is per-type), so the
    ``deprecated`` field reflects the OWNING type's deprecation.
    """
    if kind not in KINDS:
        raise UnknownKindError(f"kind {kind!r} must be one of {sorted(KINDS)!r}")

    capped_limit = max(1, min(limit, _MAX_LIMIT))
    needle = (q or "").strip().lower()

    if kind == KIND_ENTITY_TYPE:
        return _suggest_entity_types(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            needle=needle,
            limit=capped_limit,
        )
    if kind == KIND_RELATIONSHIP_TYPE:
        return _suggest_relationship_types(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            needle=needle,
            limit=capped_limit,
        )
    # KIND_PROPERTY
    if entity_type is None or not entity_type.strip():
        raise MissingEntityTypeError("kind=property requires an entity_type argument")
    return _suggest_properties(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type,
        needle=needle,
        limit=capped_limit,
    )


def _scoped(stmt, tenant_id: Optional[uuid.UUID], column):
    """Same tenant-scoping shape used elsewhere in the ontology
    module — NULL tenant matches NULL rows only."""
    if tenant_id is None:
        return stmt.where(col(column).is_(None))
    return stmt.where(col(column) == tenant_id)


def _suggest_entity_types(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    needle: str,
    limit: int,
) -> list[Suggestion]:
    stmt = select(EntityTypeDefinition)
    stmt = _scoped(stmt, tenant_id, EntityTypeDefinition.tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    if needle:
        # Postgres ``ilike`` would push the match into SQL — but
        # the library-size N is small (admin-curated tenant
        # vocabulary, ~hundreds at most), and prefix matching in
        # Python keeps the ranking tier (active vs deprecated)
        # consistent with relationship + property paths that
        # need in-Python ranking anyway.
        rows = list(session.scalars(stmt))
        rows = [r for r in rows if r.name.lower().startswith(needle)]
    else:
        rows = list(session.scalars(stmt))
    rows.sort(key=lambda r: (r.deprecated_at is not None, r.name))
    return [
        Suggestion(
            name=row.name,
            display_name=row.display_name,
            description=row.description,
            deprecated=row.deprecated_at is not None,
            extra={"property_count": len(row.properties or [])},
        )
        for row in rows[:limit]
    ]


def _suggest_relationship_types(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    needle: str,
    limit: int,
) -> list[Suggestion]:
    stmt = select(RelationshipTypeDefinition)
    stmt = _scoped(stmt, tenant_id, RelationshipTypeDefinition.tenant_id)
    stmt = stmt.where(col(RelationshipTypeDefinition.project_id) == project_id)
    rows = list(session.scalars(stmt))
    if needle:
        rows = [r for r in rows if r.name.lower().startswith(needle)]
    rows.sort(key=lambda r: (r.deprecated_at is not None, r.name))
    return [
        Suggestion(
            name=row.name,
            display_name=row.display_name,
            description=row.description,
            deprecated=row.deprecated_at is not None,
            extra={
                "from_entity_type": row.from_entity_type,
                "to_entity_type": row.to_entity_type,
                "cardinality": row.cardinality,
            },
        )
        for row in rows[:limit]
    ]


def _suggest_properties(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    entity_type: str,
    needle: str,
    limit: int,
) -> list[Suggestion]:
    stmt = select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == entity_type)
    stmt = _scoped(stmt, tenant_id, EntityTypeDefinition.tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    type_row = session.scalar(stmt)
    if type_row is None:
        # Reuse migration's TypeNotFoundError so the endpoint
        # has one error type to map to 404 across both rename
        # and autocomplete paths. Anti-enumeration: cross-tenant
        # access produces the same 404 as missing.
        raise TypeNotFoundError(f"entity type {entity_type!r} not found in this tenant")
    type_deprecated = type_row.deprecated_at is not None
    # Sort the property declarations by name BEFORE matching so
    # the early-exit on limit produces deterministic results.
    # Without the pre-sort, a 50-property type with limit=20
    # would return 20 *arbitrary* properties depending on JSONB
    # iteration order.
    raw_props = sorted(
        (
            p
            for p in (type_row.properties or [])
            if isinstance(p, dict) and isinstance(p.get("name"), str)
        ),
        key=lambda p: p["name"],
    )
    suggestions: list[Suggestion] = []
    for prop in raw_props:
        name = prop["name"]
        if needle and not name.lower().startswith(needle):
            continue
        ptype = prop.get("type")
        # ``extra`` lets the editor render hints inline:
        # ``email (string, required)`` etc.
        extra: dict = {"type": ptype}
        if prop.get("required") is True:
            extra["required"] = True
        enum_values = prop.get("enum_values")
        if isinstance(enum_values, list) and enum_values:
            extra["enum_values"] = list(enum_values)
        description = prop.get("description")
        suggestions.append(
            Suggestion(
                name=name,
                # Properties don't carry display_name in the
                # library schema (deliberate — they're inline
                # in JSONB, not first-class). Title-case the
                # name for a passable label.
                display_name=name.replace("_", " ").title(),
                description=description if isinstance(description, str) else None,
                deprecated=type_deprecated,
                extra=extra,
            )
        )
        # Early exit: a pathological JSONB with thousands of
        # properties would otherwise spend CPU scanning past the
        # cap before slicing. Pre-sort + break gives bounded
        # work per request.
        if len(suggestions) >= limit:
            break
    return suggestions


__all__ = [
    "KIND_ENTITY_TYPE",
    "KIND_PROPERTY",
    "KIND_RELATIONSHIP_TYPE",
    "KINDS",
    "MissingEntityTypeError",
    "Suggestion",
    "UnknownKindError",
    "suggest",
]
