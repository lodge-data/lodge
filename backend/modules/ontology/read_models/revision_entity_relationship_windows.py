"""Bounded relationship windows with a shared empty-candidate proof.

A roster asking for 200 entities uses at most two statements for its windows.
The proof resolves their canonical identities and stops when no physical or
bundled edge can exist. Populated windows retain the complete governed query,
with per-entity limits and totals for both physical and tabular observations.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_with_certification,
)
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    canonical_relationship_ctes_sql,
    relationship_operation_params,
)
from backend.modules.ontology.read_models.revision_relationship_empty import (
    relationship_windows_proven_empty,
    requested_relationship_identity_ctes,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow
from backend.modules.permissions.data_access.rules import AccessOperation

_REQUESTED_ENDPOINT_PREDICATE = """AND (
    cr.canonical_from_entity_id = rc.canonical_entity_id
    OR cr.canonical_to_entity_id = rc.canonical_entity_id
)"""


@dataclass(frozen=True)
class EntityRelationshipWindowRows:
    canonical_entity_id: uuid.UUID
    rows: list[CanonicalRelationshipRow]
    total: int
    type_totals: dict[str, int] = field(default_factory=dict)


def canonical_relationship_windows_for_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    limit_per_entity: int | None,
    offset_per_entity: int = 0,
    operation: AccessOperation = "read",
    as_of: datetime | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    relationship_type: str | None = None,
    group_by_relationship_type: bool = False,
    type_limits: dict[str, int] | None = None,
) -> dict[uuid.UUID, EntityRelationshipWindowRows]:
    """Each requested entity's canonical relationships after ``offset_per_entity``.

    Accepted relationships of the entity and its merged members, whether stored
    as physical rows or observed by tabular bundles, resolved to canonical
    endpoints, valid at ``as_of`` when given, ordered by update time. A ``None``
    limit returns the whole window. Entities with no visible relationship still
    appear with an empty window and a total of zero.
    """

    requested_ids = list(dict.fromkeys(entity_ids))
    if not requested_ids:
        return {}
    active_revision_id, certified = active_entity_graph_revision_with_certification(
        session, project_id=project_id
    )
    # A certified revision answers each endpoint's identity with one index probe of
    # its persisted effective set. One that fell back to the delta walk computes the
    # walk once for the statement and reads every edge's endpoints from it as a keyed
    # map: probing the walk per edge costs (edges x memberships), seconds on a hub.
    walk = active_revision_id is not None and not certified
    params: dict[str, object] = {
        "active_revision_id": active_revision_id,
        "entity_ids": requested_ids,
        "project_id": project_id,
        "valid_at": as_of,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "tenant_id": tenant_id,
        "relationship_type": relationship_type,
        "relationship_limit": limit_per_entity,
        "relationship_offset": max(0, offset_per_entity),
        "type_limits": json.dumps(
            {key: max(1, value) for key, value in (type_limits or {}).items()}
        ),
        "current_project_branch_id": current_project_branch_id(),
    }
    params.update(relationship_operation_params(operation))
    identity_ctes = requested_relationship_identity_ctes(walk=walk)
    empty = relationship_windows_proven_empty(session, identity_ctes=identity_ctes, params=params)
    if empty is not None:
        return {
            entity_id: EntityRelationshipWindowRows(
                canonical_entity_id=canonical_id, rows=[], total=0
            )
            for entity_id, canonical_id in empty.items()
        }
    partition_type = ", er.relationship_type" if group_by_relationship_type else ""
    window_limit = (
        "COALESCE((CAST(:type_limits AS jsonb)->>ranked.relationship_type)::integer, "
        ":relationship_limit)"
        if group_by_relationship_type
        else ":relationship_limit"
    )
    totals = (
        """SELECT requested_id, sum(type_total) AS total_relationships,
                  jsonb_object_agg(relationship_type, type_total) AS type_totals
           FROM (SELECT requested_id, relationship_type, count(*) AS type_total
                 FROM eligible_relationships GROUP BY requested_id, relationship_type) counted
           GROUP BY requested_id"""
        if group_by_relationship_type
        else "SELECT requested_id, count(*) AS total_relationships, '{}'::jsonb AS type_totals "
        "FROM eligible_relationships GROUP BY requested_id"
    )
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {identity_ctes},
            {
                canonical_relationship_ctes_sql(
                    per_requested_entity=True,
                    operation=operation,
                    eligible_joins=(
                        "JOIN requested_canonical rc ON rc.requested_id = cr.requested_id"
                    ),
                    eligible_predicate=_REQUESTED_ENDPOINT_PREDICATE,
                    membership_map=walk,
                )
            },
            ranked AS (
                SELECT
                    er.*,
                    row_number() OVER (
                        PARTITION BY er.requested_id{partition_type}
                        ORDER BY er.updated_at DESC NULLS LAST, er.relationship_id ASC
                    ) AS position
                FROM eligible_relationships er
            ),
            totals AS (
                {totals}
            )
            SELECT
                rc.requested_id,
                rc.canonical_entity_id,
                ranked.relationship_id,
                ranked.canonical_from_entity_id,
                ranked.canonical_to_entity_id,
                COALESCE(totals.total_relationships, 0) AS total_relationships,
                totals.type_totals
            FROM requested_canonical rc
            LEFT JOIN totals ON totals.requested_id = rc.requested_id
            LEFT JOIN ranked
              ON ranked.requested_id = rc.requested_id
             AND ranked.position > :relationship_offset
             AND (CAST({window_limit} AS integer) IS NULL
                  OR ranked.position <= :relationship_offset + {window_limit})
            ORDER BY rc.requested_id, {
                "ranked.relationship_type," if group_by_relationship_type else ""
            } ranked.position
            """
        ),
        params,
    ).mappings()
    windows: dict[uuid.UUID, EntityRelationshipWindowRows] = {}
    for row in rows:
        window = windows.get(row["requested_id"])
        if window is None:
            window = EntityRelationshipWindowRows(
                canonical_entity_id=row["canonical_entity_id"],
                rows=[],
                total=int(row["total_relationships"] or 0),
                type_totals={key: int(value) for key, value in (row["type_totals"] or {}).items()},
            )
            windows[row["requested_id"]] = window
        if row["relationship_id"] is not None:
            window.rows.append(
                CanonicalRelationshipRow(
                    relationship_id=row["relationship_id"],
                    canonical_from_entity_id=row["canonical_from_entity_id"],
                    canonical_to_entity_id=row["canonical_to_entity_id"],
                )
            )
    return windows


__all__ = ["EntityRelationshipWindowRows", "canonical_relationship_windows_for_entities"]
