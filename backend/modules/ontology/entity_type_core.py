"""Entity-type governance: alias resolution onto governed definitions.

Open-vocabulary extraction mints type variants freely -- ``team``,
``sports_team``, and ``football_team`` arrive as three types for the
same real-world kind, and because resolution contracts are type-scoped,
identical entities split across variant types can never merge. The fix
mirrors predicate governance (``relationship_core``): operators curate
``type_aliases`` on :class:`EntityTypeDefinition`, and ingest/projection
canonicalize raw types through them. Unmapped types pass through
unchanged -- governance narrows vocabulary, it never blocks data.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import text
from sqlmodel import Session

_NORMALIZE = re.compile(r"[^a-z0-9]+")


def normalize_entity_type(raw: str) -> str:
    """Lowercase snake_case, collapsing runs of non-alphanumerics."""

    return _NORMALIZE.sub("_", (raw or "").strip().lower()).strip("_")


def entity_type_alias_map(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> dict[str, str]:
    """Map of normalized alias/name -> canonical type name for a project.

    Built once per ingest/projection batch. A definition's own name maps
    to itself, so canonical types survive round trips. Ambiguous aliases
    (two active definitions claiming the same alias) resolve to neither,
    matching predicate governance: a governance conflict should surface,
    not be decided by a coin flip.
    """

    rows = session.execute(
        text(
            "SELECT name, type_aliases FROM entity_type_definitions "
            "WHERE project_id = :project_id AND deprecated_at IS NULL"
        ),
        {"project_id": project_id},
    ).all()
    mapping: dict[str, str] = {}
    ambiguous: set[str] = set()
    for name, aliases in rows:
        for surface in [name, *(aliases or [])]:
            normalized = normalize_entity_type(str(surface))
            if not normalized:
                continue
            existing = mapping.get(normalized)
            if existing is not None and existing != str(name):
                ambiguous.add(normalized)
                continue
            mapping[normalized] = str(name)
    for normalized in ambiguous:
        mapping.pop(normalized, None)
    return mapping


def resolve_entity_type(raw: str, alias_map: dict[str, str]) -> str:
    """Canonicalize a raw extracted type; unmapped types pass through."""

    normalized = normalize_entity_type(raw)
    if not normalized:
        return "unknown"
    return alias_map.get(normalized, normalized)


__all__ = [
    "entity_type_alias_map",
    "normalize_entity_type",
    "resolve_entity_type",
]
