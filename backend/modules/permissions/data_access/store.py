"""Create immutable tuples and atomically replace effective principal grants.

Mutations require a governance worker's privileged transaction. The request
role's database policies refuse these writes even after role reprovisioning.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.modules.permissions.data_access.tuples import AccessRequirements


def intern_requirements(
    session: Session, project_id: uuid.UUID, requirements: AccessRequirements
) -> uuid.UUID | None:
    value = requirements.canonical()
    return session.execute(
        text(
            "SELECT lodge_intern_access_tuple(:project_id, CAST(:scopes AS jsonb), "
            "CAST(:markings AS uuid[]))"
        ),
        {
            "project_id": project_id,
            "scopes": json.dumps(value["scopes"]),
            "markings": list(requirements.markings),
        },
    ).scalar_one()


def replace_principal_grants(
    session: Session,
    project_id: uuid.UUID,
    principal: AccessPrincipal,
    *,
    source_kind: str,
    source_id: uuid.UUID,
    key_ids: Iterable[uuid.UUID] = (),
    dimension_ids: Iterable[uuid.UUID] = (),
) -> None:
    """Replace one grant source; other sources remain independently revocable.

    The caller commits the surrounding transaction together with its policy change
    and audit evidence. Database triggers update visibility in that transaction.
    """
    replace_principal_grant_sources(
        session,
        project_id,
        principal,
        {(source_kind, source_id): (frozenset(key_ids), frozenset(dimension_ids))},
    )


GrantSource = tuple[str, uuid.UUID]


def replace_principal_grant_sources(
    session: Session,
    project_id: uuid.UUID,
    principal: AccessPrincipal,
    sources: Mapping[GrantSource, tuple[Iterable[uuid.UUID], Iterable[uuid.UUID]]],
) -> None:
    """Replace several of one principal's grant sources with one delete and one insert.

    Each source maps to its new ``(key_ids, dimension_ids)``; an empty pair removes
    the source. The visibility triggers recompute a principal's visible tuples once
    per statement, so replacing sources one at a time repeated that work per source.
    """
    if not sources:
        return
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text), 1963))"),
        {"project": project_id},
    )
    params = {"project": project_id, "kind": principal.kind, "principal": principal.principal_id}
    rows = [
        (source_kind, source_id, None, key)
        for (source_kind, source_id), (keys, _dimensions) in sources.items()
        for key in set(keys)
    ] + [
        (source_kind, source_id, dimension, None)
        for (source_kind, source_id), (_keys, dimensions) in sources.items()
        for dimension in set(dimensions)
    ]
    kept = {
        "source_kinds": [row[0] for row in rows],
        "source_ids": [row[1] for row in rows],
        "dimensions": [row[2] for row in rows],
        "keys": [row[3] for row in rows],
    }
    # Only grants that end are deleted: a kept grant keeps the time it was first
    # given, and every deleted row is a real removal the evidence trigger records.
    # A grant names exactly one key or one dimension, so plain equality matches
    # it and the anti-join can hash.
    session.execute(
        text(
            "DELETE FROM access_principal_grants g WHERE g.project_id = :project "
            "AND g.principal_kind = :kind AND g.principal_id = :principal "
            "AND (g.source_kind, g.source_id) IN (SELECT * FROM unnest("
            "CAST(:replaced_kinds AS text[]), CAST(:replaced_ids AS uuid[]))) "
            "AND NOT EXISTS (SELECT 1 FROM unnest(CAST(:source_kinds AS text[]), "
            "CAST(:source_ids AS uuid[]), CAST(:dimensions AS uuid[]), CAST(:keys AS uuid[])) "
            "AS k(source_kind, source_id, dimension, key) WHERE k.source_kind = g.source_kind "
            "AND k.source_id = g.source_id AND (k.key IS NULL) = (g.key_id IS NULL) "
            "AND coalesce(k.key, k.dimension) = coalesce(g.key_id, g.dimension_id))"
        ),
        {
            **params,
            **kept,
            "replaced_kinds": [kind for kind, _ in sources],
            "replaced_ids": [identity for _, identity in sources],
        },
    )
    if not rows:
        return
    session.execute(
        text(
            "INSERT INTO access_principal_grants "
            "(tenant_id, project_id, principal_kind, principal_id, dimension_id, key_id, "
            "source_kind, source_id) SELECT p.tenant_id, p.id, :kind, :principal, "
            "g.dimension, g.key, g.source_kind, g.source_id FROM projects p CROSS JOIN "
            "unnest(CAST(:source_kinds AS text[]), CAST(:source_ids AS uuid[]), "
            "CAST(:dimensions AS uuid[]), CAST(:keys AS uuid[])) "
            "AS g(source_kind, source_id, dimension, key) WHERE p.id = :project "
            "ON CONFLICT DO NOTHING"
        ),
        {**params, **kept},
    )


def visible_tuple_ids(session: Session) -> frozenset[uuid.UUID]:
    """The database exposes only the ambient principal's own materialized set."""
    return frozenset(
        session.execute(text("SELECT tuple_id FROM principal_visible_tuples")).scalars()
    )
