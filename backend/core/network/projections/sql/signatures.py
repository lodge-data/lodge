"""Projection signature SQL for scalable network freshness checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.sql.sqltypes import String
from sqlmodel import Session

from backend.core.network.projections.sql.stages import (
    prepare_projection_entity_stage,
    prepare_projection_full_refresh_affected_entity_stage,
    prepare_projection_membership_stage,
)
from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    current_project_branch_id,
)
from backend.core.ontology.logical_relationships import (
    network_relationship_signature_sql,
    network_relationships_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


@dataclass(frozen=True)
class ProjectionRelationshipSignatureState:
    relationship_count: int
    latest_relationship_updated_at: datetime | None


@dataclass(frozen=True)
class RawProjectionRelationshipSignatureState:
    relationship_count: int
    latest_relationship_updated_at: datetime | None
    source_observation_count: int = 0


def projection_relationship_signature_state(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_types: Sequence[str],
    excluded_entity_types: Sequence[str],
    excluded_entity_type_prefixes: Sequence[str],
    active_revision_id: uuid.UUID | None,
    affected_only: bool,
) -> ProjectionRelationshipSignatureState:
    """Count projection-eligible relationships using canonical revision endpoints."""

    params: dict[str, object] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        # The freshness check must see the same overlay the stage builds from,
        # or a branch's signature is a constant and its projection never
        # refreshes.
        "current_project_branch_id": current_project_branch_id(),
        "entity_types": list(entity_types),
        "excluded_entity_types": list(excluded_entity_types),
        "excluded_prefixes": list(excluded_entity_type_prefixes),
        "active_revision_id": active_revision_id,
        "affected_only": affected_only,
    }
    has_canonical_overrides = revision_has_canonical_overrides(
        session,
        active_revision_id=active_revision_id,
    )
    read_only = _transaction_is_read_only(session)
    if not has_canonical_overrides:
        if not read_only:
            if active_revision_id is not None:
                prepare_projection_membership_stage(session, active_revision_id)
            if not affected_only:
                prepare_projection_full_refresh_affected_entity_stage(session)
            prepare_projection_entity_stage(session, params)
            row = session.execute(
                _projection_relationship_signature_without_revision_stage_sql(),
                params,
            ).one()
            return ProjectionRelationshipSignatureState(
                relationship_count=int(row[0] or 0),
                latest_relationship_updated_at=row[1],
            )
        row = session.execute(
            _projection_relationship_signature_without_revision_sql(),
            params,
        ).one()
        return ProjectionRelationshipSignatureState(
            relationship_count=int(row[0] or 0),
            latest_relationship_updated_at=row[1],
        )

    if read_only:
        row = session.execute(
            _projection_relationship_signature_with_revision_cte_sql(),
            params,
        ).one()
    else:
        prepare_projection_membership_stage(session, active_revision_id)
        if not affected_only:
            prepare_projection_full_refresh_affected_entity_stage(session)
        prepare_projection_entity_stage(session, params)
        row = session.execute(
            _projection_relationship_signature_with_membership_stage_sql(),
            params,
        ).one()
    return ProjectionRelationshipSignatureState(
        relationship_count=int(row[0] or 0),
        latest_relationship_updated_at=row[1],
    )


def revision_has_canonical_overrides(
    session: Session,
    *,
    active_revision_id: uuid.UUID | None,
) -> bool:
    if active_revision_id is None:
        return False
    row = session.execute(
        _revision_has_canonical_overrides_sql(),
        {"active_revision_id": active_revision_id},
    ).one()
    return bool(row[0])


def _transaction_is_read_only(session: Session) -> bool:
    row = session.execute(text("SHOW transaction_read_only")).one()
    return str(row[0]).lower() in {"on", "true", "1"}


def raw_projection_relationship_signature_state(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> RawProjectionRelationshipSignatureState:
    """Summarize relationship table freshness without revision endpoint expansion."""

    row = session.execute(
        _raw_projection_relationship_signature_sql(),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "current_project_branch_id": current_project_branch_id(),
        },
    ).one()
    return RawProjectionRelationshipSignatureState(
        relationship_count=int(row[0] or 0),
        latest_relationship_updated_at=row[1],
        source_observation_count=int(row[2] or 0),
    )


def _projection_relationship_signature_with_membership_stage_sql():
    return _typed_sql(
        f"""
        WITH canonical_relationships AS (
            SELECT
                er.id AS relationship_id,
                er.updated_at,
                COALESCE(from_membership.canonical_entity_id, er.from_entity_id) AS from_entity_id,
                COALESCE(to_membership.canonical_entity_id, er.to_entity_id) AS to_entity_id
            FROM ({network_relationships_sql()}) er
            LEFT JOIN network_graph_projection_revision_memberships_stage from_membership
              ON from_membership.member_entity_id = er.from_entity_id
            LEFT JOIN network_graph_projection_revision_memberships_stage to_membership
              ON to_membership.member_entity_id = er.to_entity_id
            WHERE er.project_id = :project_id
              AND (
                (:tenant_id IS NULL AND er.tenant_id IS NULL)
                OR er.tenant_id = :tenant_id
              )
              AND {branch_resource_overlay_predicate_sql("er", resource_kind="relationship")}
        )
        SELECT count(*)::bigint, max(cr.updated_at)
        FROM canonical_relationships cr
        JOIN network_graph_projection_entities_stage source_entity
          ON source_entity.id = cr.from_entity_id
        JOIN network_graph_projection_entities_stage target_entity
          ON target_entity.id = cr.to_entity_id
        WHERE cr.from_entity_id != cr.to_entity_id
        """,
        include_entity_filters=False,
    )


def _projection_relationship_signature_without_revision_stage_sql():
    return _typed_sql(
        f"""
        SELECT count(*)::bigint, max(er.updated_at)
        FROM ({network_relationships_sql()}) er
        JOIN network_graph_projection_entities_stage source_entity
          ON source_entity.id = er.from_entity_id
        JOIN network_graph_projection_entities_stage target_entity
          ON target_entity.id = er.to_entity_id
        WHERE er.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND er.tenant_id IS NULL)
            OR er.tenant_id = :tenant_id
          )
          AND {branch_resource_overlay_predicate_sql("er", resource_kind="relationship")}
          AND er.from_entity_id != er.to_entity_id
        """,
        include_entity_filters=False,
    )


def _projection_relationship_signature_with_revision_cte_sql():
    return _typed_sql(
        f"""
        WITH RECURSIVE
        {effective_revision_membership_cte(include_self_overrides=True)},
        canonical_relationships AS (
            SELECT
                er.id AS relationship_id,
                er.updated_at,
                COALESCE(from_membership.canonical_entity_id, er.from_entity_id) AS from_entity_id,
                COALESCE(to_membership.canonical_entity_id, er.to_entity_id) AS to_entity_id
            FROM ({network_relationships_sql()}) er
            LEFT JOIN effective_revision_memberships from_membership
              ON from_membership.member_entity_id = er.from_entity_id
            LEFT JOIN effective_revision_memberships to_membership
              ON to_membership.member_entity_id = er.to_entity_id
            WHERE er.project_id = :project_id
              AND (
                (:tenant_id IS NULL AND er.tenant_id IS NULL)
                OR er.tenant_id = :tenant_id
              )
              AND {branch_resource_overlay_predicate_sql("er", resource_kind="relationship")}
        )
        SELECT count(*)::bigint, max(cr.updated_at)
        FROM canonical_relationships cr
        JOIN entities source_entity ON source_entity.id = cr.from_entity_id
        JOIN entities target_entity ON target_entity.id = cr.to_entity_id
        WHERE cr.from_entity_id != cr.to_entity_id
          {_endpoint_entity_filter_sql("source_entity")}
          {_endpoint_entity_filter_sql("target_entity")}
        """,
        include_entity_filters=True,
        include_active_revision=True,
    )


def _projection_relationship_signature_without_revision_sql():
    return _typed_sql(
        f"""
        SELECT count(*)::bigint, max(er.updated_at)
        FROM ({network_relationships_sql()}) er
        JOIN entities source_entity ON source_entity.id = er.from_entity_id
        JOIN entities target_entity ON target_entity.id = er.to_entity_id
        WHERE er.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND er.tenant_id IS NULL)
            OR er.tenant_id = :tenant_id
          )
          AND {branch_resource_overlay_predicate_sql("er", resource_kind="relationship")}
          AND er.from_entity_id != er.to_entity_id
          {_endpoint_entity_filter_sql("source_entity")}
          {_endpoint_entity_filter_sql("target_entity")}
        """,
        include_entity_filters=True,
    )


def _revision_has_canonical_overrides_sql():
    return text(
        f"""
        WITH RECURSIVE
        {effective_revision_membership_cte(include_self_overrides=False)}
        SELECT EXISTS (
            SELECT 1
            FROM effective_revision_memberships
            LIMIT 1
        )
        """
    ).bindparams(bindparam("active_revision_id", type_=PG_UUID(as_uuid=True)))


def _raw_projection_relationship_signature_sql():
    return _typed_sql(network_relationship_signature_sql(), include_entity_filters=False)


def _endpoint_entity_filter_sql(alias: str) -> str:
    if alias not in {"source_entity", "target_entity"}:
        raise ValueError(f"unexpected endpoint alias: {alias!r}")
    return f"""
          AND {alias}.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND {alias}.tenant_id IS NULL)
            OR {alias}.tenant_id = :tenant_id
          )
          AND {alias}.archived_at IS NULL
          AND {branch_resource_overlay_predicate_sql(alias, resource_kind="entity")}
          AND (
            cardinality(:entity_types) = 0
            OR {alias}.entity_type = ANY(:entity_types)
          )
          AND NOT {alias}.entity_type = ANY(:excluded_entity_types)
          AND NOT EXISTS (
            SELECT 1
            FROM unnest(:excluded_prefixes) AS prefix(value)
            WHERE {alias}.entity_type LIKE prefix.value || '%'
          )
    """


def _typed_sql(
    sql: str,
    *,
    include_entity_filters: bool,
    include_active_revision: bool = False,
):
    binds: list[Any] = [
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("current_project_branch_id", type_=PG_UUID(as_uuid=True)),
    ]
    if include_entity_filters:
        binds.extend(
            [
                bindparam("entity_types", type_=ARRAY(String())),
                bindparam("excluded_entity_types", type_=ARRAY(String())),
                bindparam("excluded_prefixes", type_=ARRAY(String())),
            ]
        )
    if include_active_revision:
        binds.append(bindparam("active_revision_id", type_=PG_UUID(as_uuid=True)))
    return text(sql).bindparams(*binds)
