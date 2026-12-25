"""Temporary staging tables for set-based network projection SQL."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.sql.sqltypes import String
from sqlmodel import Session

from backend.core.network.projections.evidence import EVIDENCE_CLASS_SQL
from backend.core.ontology.branch_scope import branch_resource_overlay_predicate_sql
from backend.core.ontology.logical_relationships import network_relationship_projection_sql
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def prepare_projection_full_refresh_affected_entity_stage(session: Session) -> None:
    """Create the empty affected-entity relation required by full refresh SQL."""

    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_affected_entities"))
    session.execute(
        text(
            "CREATE TEMP TABLE network_graph_projection_affected_entities "
            "(entity_id uuid) ON COMMIT DROP"
        )
    )


def prepare_projection_entity_stage(session: Session, params: dict[str, object]) -> None:
    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_entities_stage"))
    if params.get("active_revision_id") is None:
        session.execute(_create_projection_entity_stage_sql(), params)
    else:
        session.execute(_create_revision_projection_entity_stage_sql(), params)
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX network_graph_projection_entities_stage_id_idx
            ON network_graph_projection_entities_stage (id)
            """
        )
    )
    session.execute(text("ANALYZE network_graph_projection_entities_stage"))


def prepare_projection_membership_stage(
    session: Session,
    active_revision_id: uuid.UUID | None,
) -> None:
    session.execute(
        text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_revision_memberships_stage")
    )
    if active_revision_id is None:
        return
    session.execute(
        _create_projection_membership_stage_sql(),
        {"active_revision_id": active_revision_id},
    )
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX network_graph_projection_revision_memberships_stage_member_idx
            ON network_graph_projection_revision_memberships_stage (member_entity_id)
            """
        )
    )
    session.execute(text("ANALYZE network_graph_projection_revision_memberships_stage"))


def _create_projection_membership_stage_sql():
    return text(
        f"""
        CREATE TEMP TABLE network_graph_projection_revision_memberships_stage
        ON COMMIT DROP
        AS
        WITH RECURSIVE
        {effective_revision_membership_cte(include_self_overrides=True)}
        SELECT canonical_entity_id, member_entity_id
        FROM effective_revision_memberships
        """
    ).bindparams(bindparam("active_revision_id", type_=PG_UUID(as_uuid=True)))


def _create_projection_entity_stage_sql():
    return _typed_stage_sql(
        f"""
        CREATE TEMP TABLE network_graph_projection_entities_stage
        ON COMMIT DROP
        AS
        SELECT e.id, e.entity_type, e.mention_count, e.updated_at
        FROM entities e
        WHERE e.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND e.tenant_id IS NULL)
            OR e.tenant_id = :tenant_id
          )
          AND e.archived_at IS NULL
          -- Branch overlay: a branch is a real checkout, so its projection is
          -- built from Main rows plus the branch's own rows (branch winning).
          -- The old Main-only predicate predates real
          -- branches and rendered any branch-resident ontology as an empty
          -- graph.
          AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
          AND (
            cardinality(:entity_types) = 0
            OR e.entity_type = ANY(:entity_types)
          )
          AND NOT e.entity_type = ANY(:excluded_entity_types)
          AND NOT EXISTS (
            SELECT 1
            FROM unnest(:excluded_prefixes) AS prefix(value)
            WHERE e.entity_type LIKE prefix.value || '%'
          )
          AND (NOT :affected_only OR EXISTS (
            SELECT 1 FROM network_graph_projection_affected_entities affected
            WHERE affected.entity_id = e.id
          ))
        """,
        include_entity_filters=True,
        include_active_revision=False,
    )


def _create_revision_projection_entity_stage_sql():
    return _typed_stage_sql(
        f"""
        CREATE TEMP TABLE network_graph_projection_entities_stage
        ON COMMIT DROP
        AS
        SELECT e.id, e.entity_type, e.mention_count, e.updated_at
        FROM entities e
        LEFT JOIN network_graph_projection_revision_memberships_stage membership
          ON membership.member_entity_id = e.id
        WHERE e.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND e.tenant_id IS NULL)
            OR e.tenant_id = :tenant_id
          )
          AND e.archived_at IS NULL
          -- Branch overlay: Main rows plus the projection's branch, branch
          -- winning (see the first entity stage above).
          AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
          AND membership.member_entity_id IS NULL
          AND (
            cardinality(:entity_types) = 0
            OR e.entity_type = ANY(:entity_types)
          )
          AND NOT e.entity_type = ANY(:excluded_entity_types)
          AND NOT EXISTS (
            SELECT 1
            FROM unnest(:excluded_prefixes) AS prefix(value)
            WHERE e.entity_type LIKE prefix.value || '%'
          )
          AND (NOT :affected_only OR EXISTS (
            SELECT 1 FROM network_graph_projection_affected_entities affected
            WHERE affected.entity_id = e.id
          ))
        """,
        include_entity_filters=True,
        include_active_revision=False,
    )


def prepare_projection_relationship_inputs(session: Session, params: dict[str, object]) -> None:
    """Read and analyze canonical topology once for discovery and endpoint joins."""
    session.execute(
        text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_relationship_inputs")
    )
    session.execute(
        text(
            f"""
            CREATE TEMP TABLE network_graph_projection_relationship_inputs ON COMMIT DROP AS
            SELECT rel.id, rel.updated_at, rel.project_id, rel.tenant_id,
                   rel.project_branch_id, rel.from_entity_id, rel.to_entity_id,
                   rel.relationship_type, rel.review_status,
                   ({EVIDENCE_CLASS_SQL})::smallint AS evidence_class
            FROM ({network_relationship_projection_sql()}) rel
            """,
        ).bindparams(
            *(
                bindparam(name, type_=PG_UUID(as_uuid=True))
                for name in ("project_id", "tenant_id", "current_project_branch_id")
            )
        ),
        params,
    )
    session.execute(
        text(
            "CREATE UNIQUE INDEX network_graph_projection_relationship_inputs_id_idx "
            "ON network_graph_projection_relationship_inputs (id)"
        )
    )
    session.execute(text("ANALYZE network_graph_projection_relationship_inputs"))


def prepare_projection_relationship_stage(session: Session, params: dict[str, object]) -> None:
    """Stage the projectable relationships, already classified by evidence.

    Evidence is classified in the input snapshot before endpoint remapping.
    Remapped endpoints cannot identify a single original relationship, so the
    edge insert must consume the staged class.
    """

    session.execute(
        text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_relationships_stage")
    )
    if params.get("active_revision_id") is None and not params.get("foreign_memberships"):
        session.execute(
            _create_projection_relationship_stage_without_revision_sql(),
            params,
        )
    else:
        session.execute(
            _create_projection_relationship_stage_sql(),
            params,
        )
    # One row per logical relationship (the reader is DISTINCT ON id); the
    # trailing columns let the edge cleanup anti-join match its whole predicate
    # from the index instead of scanning the heap per edge.
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX network_graph_projection_relationships_stage_key_idx
            ON network_graph_projection_relationships_stage
            (relationship_id, from_entity_id, to_entity_id, relationship_type, evidence_class)
            """
        )
    )
    session.execute(text("ANALYZE network_graph_projection_relationships_stage"))


def _create_projection_relationship_stage_sql():
    return _typed_stage_sql(
        f"""
        CREATE TEMP TABLE network_graph_projection_relationships_stage
        ON COMMIT DROP
        AS
        WITH canonical_relationships AS (
            SELECT
                rel.id AS relationship_id,
                COALESCE(from_membership.canonical_entity_id, rel.from_entity_id)
                  AS from_entity_id,
                COALESCE(to_membership.canonical_entity_id, rel.to_entity_id) AS to_entity_id,
                rel.relationship_type,
                rel.evidence_class
            FROM network_graph_projection_relationship_inputs rel
            LEFT JOIN network_graph_projection_revision_memberships_stage from_membership
              ON from_membership.member_entity_id = rel.from_entity_id
            LEFT JOIN network_graph_projection_revision_memberships_stage to_membership
              ON to_membership.member_entity_id = rel.to_entity_id
            WHERE rel.project_id = :project_id
              AND (
                (:tenant_id IS NULL AND rel.tenant_id IS NULL)
                OR rel.tenant_id = :tenant_id
              )
              -- Proposed/rejected/superseded edges are data, not facts.
              -- Explicit operator assertions are facts alongside reviewed
              -- accepted edges and must remain visible in the graph.
              AND rel.review_status IN ('accepted', 'manual_asserted')
              AND {branch_resource_overlay_predicate_sql("rel", resource_kind="relationship")}
              AND (NOT :affected_only OR EXISTS (
                SELECT 1 FROM network_graph_projection_affected_entities affected
                WHERE affected.entity_id IN (rel.from_entity_id, rel.to_entity_id)
              ))
        )
        SELECT
            cr.relationship_id,
            cr.from_entity_id,
            cr.to_entity_id,
            cr.relationship_type,
            cr.evidence_class
        FROM canonical_relationships cr
        JOIN network_graph_projection_entities_stage source_entity
          ON source_entity.id = cr.from_entity_id
        JOIN network_graph_projection_entities_stage target_entity
          ON target_entity.id = cr.to_entity_id
        WHERE cr.from_entity_id != cr.to_entity_id
        """,
        include_entity_filters=False,
        include_active_revision=False,
    )


def _create_projection_relationship_stage_without_revision_sql():
    return _typed_stage_sql(
        f"""
        CREATE TEMP TABLE network_graph_projection_relationships_stage
        ON COMMIT DROP
        AS
        SELECT
            rel.id AS relationship_id,
            rel.from_entity_id,
            rel.to_entity_id,
            rel.relationship_type,
            rel.evidence_class
        FROM network_graph_projection_relationship_inputs rel
        JOIN network_graph_projection_entities_stage source_entity
          ON source_entity.id = rel.from_entity_id
        JOIN network_graph_projection_entities_stage target_entity
          ON target_entity.id = rel.to_entity_id
        WHERE rel.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND rel.tenant_id IS NULL)
            OR rel.tenant_id = :tenant_id
          )
          AND rel.from_entity_id != rel.to_entity_id
          -- Proposed/rejected/superseded edges are data, not facts.
          -- Explicit operator assertions are facts alongside reviewed
          -- accepted edges and must remain visible in the graph.
          AND rel.review_status IN ('accepted', 'manual_asserted')
          AND {branch_resource_overlay_predicate_sql("rel", resource_kind="relationship")}
          AND (NOT :affected_only OR EXISTS (
            SELECT 1 FROM network_graph_projection_affected_entities affected
            WHERE affected.entity_id IN (rel.from_entity_id, rel.to_entity_id)
          ))
        """,
        include_entity_filters=False,
        include_active_revision=False,
    )


def prepare_projection_degree_stage(session: Session) -> None:
    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_degree_stage"))
    session.execute(_create_projection_degree_stage_sql())
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX network_graph_projection_degree_stage_entity_idx
            ON network_graph_projection_degree_stage (entity_id)
            """
        )
    )
    session.execute(text("ANALYZE network_graph_projection_degree_stage"))


def _create_projection_degree_stage_sql():
    return text(
        """
        CREATE TEMP TABLE network_graph_projection_degree_stage
        ON COMMIT DROP
        AS
        SELECT endpoint.entity_id, count(*)::integer AS degree
        FROM (
            SELECT from_entity_id AS entity_id FROM network_graph_projection_relationships_stage
            UNION ALL
            SELECT to_entity_id AS entity_id FROM network_graph_projection_relationships_stage
        ) endpoint
        GROUP BY endpoint.entity_id
        """
    )


def prepare_projection_node_stage(session: Session, projection_id: uuid.UUID) -> None:
    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_nodes_stage"))
    session.execute(_create_projection_node_stage_sql(), {"projection_id": projection_id})
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX network_graph_projection_nodes_stage_entity_idx
            ON network_graph_projection_nodes_stage (entity_id)
            """
        )
    )
    session.execute(text("ANALYZE network_graph_projection_nodes_stage"))


def _create_projection_node_stage_sql():
    return text(
        """
        CREATE TEMP TABLE network_graph_projection_nodes_stage
        ON COMMIT DROP
        AS
        SELECT entity_id, lod_rank, community
        FROM network_graph_projection_nodes
        WHERE projection_id = :projection_id
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _typed_stage_sql(
    sql: str,
    *,
    include_entity_filters: bool,
    include_active_revision: bool = True,
):
    binds: list[Any] = [
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("current_project_branch_id", type_=PG_UUID(as_uuid=True)),
        bindparam("affected_only", type_=Boolean()),
    ]
    if include_active_revision:
        binds.append(bindparam("active_revision_id", type_=PG_UUID(as_uuid=True)))
    if include_entity_filters:
        binds.extend(
            [
                bindparam("entity_types", type_=ARRAY(String())),
                bindparam("excluded_entity_types", type_=ARRAY(String())),
                bindparam("excluded_prefixes", type_=ARRAY(String())),
            ]
        )
    return text(sql).bindparams(*binds)
