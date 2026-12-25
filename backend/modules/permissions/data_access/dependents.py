"""Find what else a changed record can change the access of.

A rule that reads a related record's field depends on that record, and a person
linked to a record depends on what that record is related to. A change therefore
reaches every record and person within the longest path any rule follows.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.rule_store import (
    StoredRule,
    _expressions,
    related_paths,
)
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    GrantRule,
    RelatedValues,
    RelationshipStep,
)

NEIGHBORHOOD_LIMIT = 50_000


@dataclass(frozen=True)
class Reach:
    """How far rules look: relationship hops, and whether lineage edges count."""

    entity_hops: int = 0
    lineage_hops: int = 0

    @property
    def any(self) -> bool:
        return bool(self.entity_hops or self.lineage_hops)


def reach_of(rules: Iterable[StoredRule]) -> Reach:
    entity = lineage = 0
    for stored in rules:
        rule = stored.rule
        expressions = _expressions(rule)
        for expression in expressions:
            if not isinstance(expression, RelatedValues):
                continue
            steps = expression.path
            entity = max(entity, sum(1 for step in steps if step.domain == "entity"))
            lineage = max(lineage, sum(1 for step in steps if step.domain == "lineage"))
    return Reach(entity, lineage)


def has_linked_grants(rules: Iterable[StoredRule]) -> bool:
    return any(
        isinstance(stored.rule, GrantRule) and stored.rule.selector.source == "linked_entity"
        for stored in rules
    )


def has_related_classification(rules: Iterable[StoredRule]) -> bool:
    return any(
        isinstance(stored.rule, ClassificationRule)
        and any(isinstance(value, RelatedValues) for value in _expressions(stored.rule))
        for stored in rules
    )


class NeighborhoodTooLarge(RuntimeError):
    """The affected set exceeds what one change should recompute incrementally."""


def _instance_family(
    session: Session, project: uuid.UUID, seeds: Iterable[tuple[str, uuid.UUID]]
) -> set[tuple[str, uuid.UUID]]:
    found = set(seeds)
    if not found:
        return found
    # Keep the two lookups keyed by each seed. Flattening the lateral queries
    # can select a project-wide join while the worker holds the access lock.
    rows = session.execute(
        text(
            "SELECT DISTINCT seed.kind,family.asset_id "
            "FROM jsonb_to_recordset(CAST(:seeds AS jsonb)) "
            "seed(kind text,id uuid) "
            "CROSS JOIN LATERAL ("
            " SELECT logical_asset_id FROM lodge_private.asset_access_instances "
            " WHERE project_id=:project AND asset_kind=seed.kind AND asset_id=seed.id "
            " OFFSET 0"
            ") original "
            "CROSS JOIN LATERAL ("
            " SELECT asset_id FROM lodge_private.asset_access_instances "
            " WHERE project_id=:project AND asset_kind=seed.kind "
            " AND logical_asset_id=original.logical_asset_id "
            " OFFSET 0"
            ") family"
        ),
        {
            "project": project,
            "seeds": json.dumps(
                [{"kind": kind, "id": str(identifier)} for kind, identifier in found]
            ),
        },
    ).all()
    found.update((kind, identifier) for kind, identifier in rows)
    if len(found) > NEIGHBORHOOD_LIMIT:
        raise NeighborhoodTooLarge(f"more than {NEIGHBORHOOD_LIMIT} records are affected")
    return found


def entity_neighborhood(
    session: Session, project_id: uuid.UUID, seeds: Iterable[uuid.UUID], hops: int
) -> set[uuid.UUID]:
    """Entities within `hops` relationships of the seeds, either direction, seeds included.

    Each step widens through entity merges, as traversal reads across them: an
    entity's survivor and the members merged into it stand for one another.
    """
    seen = _entity_family(session, project_id, seeds)
    frontier = set(seen)
    for _ in range(hops):
        if not frontier:
            break
        rows = session.execute(
            text(
                "SELECT from_entity_id, to_entity_id FROM entity_relationships "
                "WHERE project_id = :project "
                "AND (from_entity_id = ANY(:ids) OR to_entity_id = ANY(:ids))"
            ),
            {"project": project_id, "ids": list(frontier)},
        )
        from backend.modules.permissions.data_access.bundled_relationships import (
            bundled_endpoint_pairs,
        )

        pairs = [*rows, *bundled_endpoint_pairs(session, project_id, entities=list(frontier))]
        reached = _entity_family(session, project_id, (end for pair in pairs for end in pair))
        frontier = reached - seen
        seen |= reached
        if len(seen) > NEIGHBORHOOD_LIMIT:
            raise NeighborhoodTooLarge(f"more than {NEIGHBORHOOD_LIMIT} records are affected")
    return seen


EntityPath = tuple[RelationshipStep, ...]


def entity_paths(rules: Iterable[StoredRule]) -> tuple[EntityPath, ...] | None:
    """The distinct relationship paths the rules follow, or None if one mixes in lineage.

    Lineage-only paths are left to ``lineage_neighborhood``. A path that mixes
    lineage and relationship steps cannot be walked back over relationships
    alone, so its caller keeps the untyped neighborhood.
    """
    paths: set[EntityPath] = set()
    for path in related_paths(stored.rule for stored in rules):
        domains = {step.domain for step in path}
        if len(domains) > 1:
            return None
        if domains == {"entity"}:
            paths.add(path)
    return tuple(paths)


def rule_dependents(
    session: Session,
    project_id: uuid.UUID,
    seeds: Iterable[uuid.UUID],
    rules: Iterable[StoredRule],
    hops: int,
) -> set[uuid.UUID]:
    """Entities whose requirement under ``rules`` can read one of the seeds, seeds included.

    The walk follows only the relationship types and directions the rules'
    paths follow. A rule whose path mixes lineage and relationship steps keeps
    the untyped ``hops`` neighborhood.
    """
    paths = entity_paths(rules)
    if paths is None:
        return entity_neighborhood(session, project_id, seeds, hops)
    return path_dependents(session, project_id, seeds, paths)


def path_dependents(
    session: Session, project_id: uuid.UUID, seeds: Iterable[uuid.UUID], paths: Iterable[EntityPath]
) -> set[uuid.UUID]:
    """Entities whose rule paths can read one of the seeds, seeds included.

    A seed changes what a path reads only where it stands on that path: k steps
    from the record the path starts at. Walking back those k steps, each over
    its own relationship type in the reverse direction, finds every such
    record. Every position counts, because the seed may be an end whose field
    is read or a hop the path crosses, and a changed relationship seeds both of
    its endpoints. Each step widens through entity merges, as
    ``entity_neighborhood`` does, and every namespace counts.
    """
    family = _entity_family(session, project_id, seeds)
    found = set(family)
    for path in paths:
        for position in range(1, len(path) + 1):
            frontier = family
            for step in reversed(path[:position]):
                frontier = _step_back(session, project_id, frontier, step)
                if not frontier:
                    break
            found |= frontier
            if len(found) > NEIGHBORHOOD_LIMIT:
                raise NeighborhoodTooLarge(f"more than {NEIGHBORHOOD_LIMIT} records are affected")
    return found


def _entity_family(
    session: Session, project_id: uuid.UUID, identifiers: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    from backend.modules.permissions.data_access.merged_graph import merge_family

    family = merge_family(session, project_id, identifiers)
    records = _instance_family(
        session, project_id, (("entity", identifier) for identifier in family)
    )
    return {identifier for _, identifier in records}


def _step_back(
    session: Session, project_id: uuid.UUID, frontier: set[uuid.UUID], step: RelationshipStep
) -> set[uuid.UUID]:
    """Entities one forward ``step`` away from reaching an entity in ``frontier``."""
    if not frontier:
        return set()
    # Forward ``outgoing`` goes from ``from_entity_id`` to ``to_entity_id``, so
    # the record before an outgoing step is the edge's source.
    near, far = (
        ("from_entity_id", "to_entity_id")
        if step.direction == "outgoing"
        else ("to_entity_id", "from_entity_id")
    )
    ids = list(frontier)
    physical = session.scalars(
        text(
            f"SELECT {near} FROM entity_relationships WHERE project_id = :project "
            f"AND relationship_type = :type AND {far} = ANY(:ids)"
        ),
        {"project": project_id, "type": step.relationship_type, "ids": ids},
    )
    from backend.modules.permissions.data_access.bundled_relationships import (
        bundled_endpoint_pairs,
    )

    outgoing = step.direction == "outgoing"
    pairs = bundled_endpoint_pairs(
        session,
        project_id,
        entities=ids,
        relationship_type=step.relationship_type,
        side="target" if outgoing else "source",
    )
    bundled = {source if outgoing else target for source, target in pairs}
    return _entity_family(session, project_id, {*physical, *bundled})


def lineage_neighborhood(
    session: Session, project_id: uuid.UUID, seeds: Iterable[tuple[str, uuid.UUID]], hops: int
) -> set[tuple[str, uuid.UUID]]:
    seen = _instance_family(session, project_id, seeds)
    frontier = set(seen)
    for _ in range(hops):
        if not frontier:
            break
        rows = session.execute(
            text(
                "SELECT upstream_kind, upstream_id, downstream_kind, downstream_id FROM "
                "asset_edges "
                "WHERE tenant_id IS NOT DISTINCT FROM (SELECT tenant_id FROM "
                "projects WHERE id=:project) "
                "AND EXISTS (SELECT 1 FROM "
                "jsonb_to_recordset(CAST(:frontier AS jsonb)) "
                "f(kind text,id uuid) WHERE (f.kind=upstream_kind AND f.id=upstream_id) OR "
                "(f.kind=downstream_kind AND f.id=downstream_id))"
            ),
            {
                "project": project_id,
                "frontier": json.dumps(
                    [{"kind": kind, "id": str(identifier)} for kind, identifier in frontier]
                ),
            },
        ).all()
        candidates = {(row[0], row[1]) for row in rows} | {(row[2], row[3]) for row in rows}
        from backend.modules.assets.types import AssetKind
        from backend.modules.permissions.data_access.record_source import records_by_id

        reached: set[tuple[str, uuid.UUID]] = set()
        for kind in {kind for kind, _ in candidates}:
            try:
                asset_kind = AssetKind(kind)
            except ValueError:
                continue
            reached.update(
                (kind, uuid.UUID(str(record["id"])))
                for record in records_by_id(
                    session,
                    project_id,
                    asset_kind,
                    [identifier for candidate, identifier in candidates if candidate == kind],
                    include_branches=True,
                    include_archived=True,
                )
            )
        reached = _instance_family(session, project_id, reached)
        frontier = reached - seen
        seen |= reached
        if len(seen) > NEIGHBORHOOD_LIMIT:
            raise NeighborhoodTooLarge(f"more than {NEIGHBORHOOD_LIMIT} records are affected")
    return seen


def enqueue_dependent_records(
    session: Session,
    project_id: uuid.UUID,
    records: Iterable[tuple[str, uuid.UUID]],
) -> int:
    """Queue reclassification of `records` without expanding them again.

    Each re-check is marked `reached`, also on a re-check already queued: a
    reached record keeps serving its committed requirement until the re-check
    commits, so copies of it wait for that re-check, and the worker leases
    reached records ahead of re-checks that cannot change anything.
    """
    items = sorted({(kind, str(identifier)) for kind, identifier in records})
    if not items:
        return 0
    return session.execute(
        text(
            "WITH inserted AS (INSERT INTO access_work(tenant_id, project_id, kind, asset_kind, "
            "target_id, payload) SELECT p.tenant_id, p.id, 'record', i.kind, i.id, "
            '\'{"expand": false, "reached": true}\'::jsonb FROM projects p, '
            "jsonb_to_recordset(CAST(:items AS jsonb)) AS i(kind text, id text) "
            "WHERE p.id = :project "
            "ON CONFLICT (project_id, asset_kind, target_id) "
            "WHERE kind = 'record' AND status = 'queued' "
            "DO UPDATE SET payload = access_work.payload || '{\"reached\": true}'::jsonb "
            "RETURNING 1) SELECT count(*) FROM inserted"
        ),
        {"project": project_id, "items": json.dumps([{"kind": k, "id": i} for k, i in items])},
    ).scalar_one()


def enqueue_linked_principals(
    session: Session, project_id: uuid.UUID, entity_ids: Iterable[uuid.UUID]
) -> int:
    """Queue a grant refresh for everyone linked to one of `entity_ids`."""
    return session.execute(
        text(
            "WITH inserted AS (INSERT INTO access_work(tenant_id, project_id, kind, "
            "principal_kind, target_id) SELECT DISTINCT l.tenant_id, l.project_id, 'principal', "
            "l.principal_kind, l.principal_id FROM access_principal_links l "
            "WHERE l.project_id = :project AND l.entity_id = ANY(:ids) ON CONFLICT DO NOTHING "
            "RETURNING 1) SELECT count(*) FROM inserted"
        ),
        {"project": project_id, "ids": list(entity_ids)},
    ).scalar_one()
