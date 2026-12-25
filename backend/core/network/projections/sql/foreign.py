"""Foreign endpoint nodes for a projection: the entities of other projects one hop out.

A project's relationships may end at entities of another project of the tenant
(rule 4 of the shared ontology). The projection draws those entities as nodes,
marked with their owning project, and nothing beyond them: the edges of the
other project's own graph are not followed.

The projects come from relationship types and stored links. Each foreign
endpoint is read on its owner's Main (rule 3) and follows the owner's persisted
memberships to its survivor (rule 6), so a merge in the owner changes the node
at the next refresh. An endpoint the owner archived is left out, exactly as an
archived entity of the project itself is.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.sqltypes import Boolean, String
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql

_DECLARED_SQL = text(
    """
    SELECT owner.id, owner.active_entity_graph_revision_id
    FROM projects owner
    JOIN projects home ON home.id = :project_id
    WHERE owner.id <> home.id
      AND owner.tenant_id IS NOT DISTINCT FROM home.tenant_id
      AND owner.id IN (
          SELECT declared.from_type_project_id FROM relationship_type_definitions declared
          WHERE declared.project_id = :project_id AND declared.from_type_project_id IS NOT NULL
          UNION
          SELECT declared.to_type_project_id FROM relationship_type_definitions declared
          WHERE declared.project_id = :project_id AND declared.to_type_project_id IS NOT NULL
          UNION
          SELECT edge.from_entity_project_id FROM entity_relationships edge
          WHERE edge.project_id = :project_id AND edge.from_entity_project_id IS NOT NULL
          UNION
          SELECT edge.to_entity_project_id FROM entity_relationships edge
          WHERE edge.project_id = :project_id AND edge.to_entity_project_id IS NOT NULL
      )
    ORDER BY owner.id
    """
).bindparams(bindparam("project_id", type_=PG_UUID(as_uuid=True)))


@dataclass(frozen=True)
class ForeignScope:
    """Foreign projects referenced by types or links, with their active revisions."""

    project_ids: tuple[uuid.UUID, ...] = ()
    revision_ids: tuple[uuid.UUID, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.project_ids)


def foreign_scope(session: Session, *, project_id: uuid.UUID) -> ForeignScope:
    rows = session.execute(_DECLARED_SQL, {"project_id": project_id}).all()
    return ForeignScope(
        project_ids=tuple(row[0] for row in rows),
        revision_ids=tuple(row[1] for row in rows if row[1] is not None),
    )


def stage_foreign_memberships(session: Session, scope: ForeignScope, *, stage_exists: bool) -> None:
    """Add the owners' redirects to the membership stage, creating it when the project has none."""

    if not scope:
        return
    if not stage_exists:
        session.execute(
            text(
                "CREATE TEMP TABLE network_graph_projection_revision_memberships_stage "
                "(canonical_entity_id uuid, member_entity_id uuid) ON COMMIT DROP"
            )
        )
        session.execute(
            text(
                "CREATE UNIQUE INDEX "
                "network_graph_projection_revision_memberships_stage_member_idx "
                "ON network_graph_projection_revision_memberships_stage (member_entity_id)"
            )
        )
    if scope.revision_ids:
        session.execute(
            text(
                "INSERT INTO network_graph_projection_revision_memberships_stage "
                "(canonical_entity_id, member_entity_id) "
                "SELECT persisted.canonical_entity_id, persisted.member_entity_id "
                "FROM entity_graph_effective_memberships persisted "
                "WHERE persisted.revision_id = ANY(CAST(:revision_ids AS uuid[])) "
                "AND persisted.canonical_entity_id <> persisted.member_entity_id "
                "AND EXISTS (SELECT 1 FROM entity_graph_effective_membership_completions done "
                "WHERE done.revision_id = persisted.revision_id) "
                "ON CONFLICT (member_entity_id) DO NOTHING"
            ),
            {"revision_ids": list(scope.revision_ids)},
        )
    session.execute(text("ANALYZE network_graph_projection_revision_memberships_stage"))


#: The foreign endpoints of the relationships a refresh reads, as staged rows.
#: Only endpoints that can be foreign are looked up in ``entities``: the
#: relationships come from the refresh's own input set (an incremental refresh
#: reads the ones touching affected entities), less the project's own entities
#: already staged.
FOREIGN_STAGE_SELECT = f"""
            WITH read_relationships AS (
                SELECT rel.from_entity_id, rel.to_entity_id
                FROM network_graph_projection_relationship_inputs rel
                WHERE rel.project_id = :project_id
                  AND (NOT :affected_only OR EXISTS (
                    SELECT 1 FROM network_graph_projection_affected_entities affected
                    WHERE affected.entity_id IN (rel.from_entity_id, rel.to_entity_id)
                  ))
            ), candidate AS MATERIALIZED (
                SELECT endpoint.id FROM (
                    SELECT DISTINCT
                        COALESCE(membership.canonical_entity_id, raw.entity_id) AS id
                    FROM (
                        SELECT from_entity_id AS entity_id FROM read_relationships
                        UNION
                        SELECT to_entity_id FROM read_relationships
                    ) raw
                    LEFT JOIN network_graph_projection_revision_memberships_stage membership
                      ON membership.member_entity_id = raw.entity_id
                ) endpoint
                WHERE NOT EXISTS (
                    SELECT 1 FROM network_graph_projection_entities_stage own
                    WHERE own.id = endpoint.id
                )
            )
            SELECT e.id, e.project_id, e.entity_type, e.mention_count, e.updated_at
            FROM candidate
            JOIN entities e ON e.id = candidate.id
            WHERE e.project_id = ANY(CAST(:foreign_project_ids AS uuid[]))
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND {main_owned_sql("e", table="entities")}
              AND NOT e.entity_type = ANY(CAST(:excluded_entity_types AS text[]))
              AND NOT EXISTS (
                  SELECT 1 FROM unnest(CAST(:excluded_prefixes AS text[])) AS prefix(value)
                  WHERE e.entity_type LIKE prefix.value || '%'
              )
"""


def foreign_stage_statement(prefix: str = "") -> TextClause:
    """``prefix`` followed by ``FOREIGN_STAGE_SELECT``, with its bind types."""

    return text(prefix + FOREIGN_STAGE_SELECT).bindparams(
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("affected_only", type_=Boolean()),
        bindparam("excluded_entity_types", type_=ARRAY(String())),
        bindparam("excluded_prefixes", type_=ARRAY(String())),
    )


def foreign_stage_binds(params: dict[str, object], scope: ForeignScope) -> dict[str, object]:
    """The binds of ``foreign_stage_statement`` for a refresh's ``params`` and ``scope``."""

    return {
        "project_id": params["project_id"],
        "tenant_id": params["tenant_id"],
        "affected_only": bool(params["affected_only"]),
        "excluded_entity_types": params["excluded_entity_types"],
        "excluded_prefixes": params["excluded_prefixes"],
        "foreign_project_ids": list(scope.project_ids),
    }


def stage_foreign_entities(
    session: Session, params: dict[str, object], scope: ForeignScope
) -> None:
    """Stage the foreign endpoints of the project's relationships as nodes of its projection."""

    if not scope:
        return
    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_foreign_stage"))
    session.execute(
        foreign_stage_statement(
            "CREATE TEMP TABLE network_graph_projection_foreign_stage ON COMMIT DROP AS"
        ),
        foreign_stage_binds(params, scope),
    )
    session.execute(
        text(
            "INSERT INTO network_graph_projection_entities_stage "
            "(id, entity_type, mention_count, updated_at) "
            "SELECT id, entity_type, mention_count, updated_at "
            "FROM network_graph_projection_foreign_stage "
            "ON CONFLICT (id) DO NOTHING"
        )
    )
    session.execute(text("ANALYZE network_graph_projection_entities_stage"))
    session.execute(text("ANALYZE network_graph_projection_foreign_stage"))


__all__ = [
    "FOREIGN_STAGE_SELECT",
    "ForeignScope",
    "foreign_scope",
    "foreign_stage_binds",
    "foreign_stage_statement",
    "stage_foreign_entities",
    "stage_foreign_memberships",
]
