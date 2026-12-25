"""Active ontology revision visibility for project workspace assets."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlmodel import Session

from backend.modules.assets.types import AssetKind


@dataclass(frozen=True)
class WorkspaceRevisionProjection:
    """Revision-aware columns joined to one workspace asset union."""

    from_clause: sa.FromClause
    visible: sa.ColumnElement[bool] | None
    size_metric: sa.ColumnElement
    merged_record_count: sa.ColumnElement


@dataclass(frozen=True)
class WorkspaceRevisionMembership:
    """The indexed persisted set and its recursive fallback for one revision."""

    revision_id: uuid.UUID
    fallback: sa.Subquery


def apply_entity_revision_aggregates(
    session: Session,
    project_id: uuid.UUID,
    rows: list[dict],
) -> None:
    """Replace raw entity sizes with active-revision canonical totals."""

    entity_ids = [row["id"] for row in rows if row["kind"] == AssetKind.ENTITY.value]
    if not entity_ids:
        return
    from backend.modules.ontology.read_model_entities import active_entity_aggregates

    aggregates = active_entity_aggregates(
        session,
        project_id=project_id,
        entity_ids=entity_ids,
    )
    for row in rows:
        if row["kind"] != AssetKind.ENTITY.value:
            continue
        aggregate = aggregates.get(row["id"])
        row["merged_record_count"] = 1 + (aggregate.merged_records if aggregate else 0)
        if aggregate is not None:
            row["size_metric"] = int(row["size_metric"] or 0) + aggregate.merged_mentions


def active_revision_members(
    session: Session,
    project_id: uuid.UUID,
) -> WorkspaceRevisionMembership | None:
    """Return effective member ids hidden by the active graph revision."""

    from backend.modules.ontology.active_revision_access import (
        active_entity_graph_revision_id,
    )
    from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
        effective_revision_membership_cte,
    )

    revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if revision_id is None:
        return None
    fallback = (
        sa.text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte()}
            SELECT DISTINCT member_entity_id
            FROM effective_revision_memberships
            """
        )
        .bindparams(active_revision_id=revision_id)
        .columns(member_entity_id=sa.Uuid())
        .subquery("active_revision_members")
    )
    return WorkspaceRevisionMembership(revision_id, fallback)


def workspace_revision_projection(
    session: Session,
    project_id: uuid.UUID,
    unioned: sa.Subquery,
) -> WorkspaceRevisionProjection:
    """Join one revision aggregate for visibility, size, and record totals."""

    from backend.modules.ontology.active_revision_access import (
        active_entity_graph_revision_id,
    )
    from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
        effective_revision_membership_cte,
    )

    entity_kind = unioned.c.kind == AssetKind.ENTITY.value
    revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if revision_id is None:
        return WorkspaceRevisionProjection(
            from_clause=unioned,
            visible=None,
            size_metric=unioned.c.size_metric,
            merged_record_count=sa.case((entity_kind, 1), else_=sa.null()),
        )

    aggregate = (
        sa.text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte()},
            component_totals AS (
                SELECT
                    membership.canonical_entity_id AS entity_id,
                    COALESCE(SUM(member.mention_count), 0)::bigint AS merged_mentions,
                    COUNT(member.id)::bigint AS merged_records
                FROM effective_revision_memberships membership
                JOIN entities member
                  ON member.id = membership.member_entity_id
                 AND member.project_id = :project_id
                GROUP BY membership.canonical_entity_id
            ),
            revision_entity_rows AS (
                SELECT
                    membership.member_entity_id AS entity_id,
                    TRUE AS is_member,
                    0::bigint AS merged_mentions,
                    0::bigint AS merged_records
                FROM effective_revision_memberships membership
                UNION ALL
                SELECT
                    totals.entity_id,
                    FALSE AS is_member,
                    totals.merged_mentions,
                    totals.merged_records
                FROM component_totals totals
            )
            SELECT
                entity_id,
                BOOL_OR(is_member) AS is_member,
                MAX(merged_mentions)::bigint AS merged_mentions,
                MAX(merged_records)::bigint AS merged_records
            FROM revision_entity_rows
            GROUP BY entity_id
            """
        )
        .bindparams(active_revision_id=revision_id, project_id=project_id)
        .columns(
            entity_id=sa.Uuid(),
            is_member=sa.Boolean(),
            merged_mentions=sa.BigInteger(),
            merged_records=sa.BigInteger(),
        )
        .subquery("workspace_entity_revision")
    )
    joined = unioned.outerjoin(
        aggregate,
        sa.and_(entity_kind, aggregate.c.entity_id == unioned.c.id),
    )
    visible = sa.or_(
        unioned.c.kind != AssetKind.ENTITY.value,
        aggregate.c.is_member.is_not(True),
    )
    size_metric = sa.case(
        (
            entity_kind,
            sa.func.coalesce(unioned.c.size_metric, 0)
            + sa.func.coalesce(aggregate.c.merged_mentions, 0),
        ),
        else_=unioned.c.size_metric,
    )
    merged_record_count = sa.case(
        (
            entity_kind,
            1 + sa.func.coalesce(aggregate.c.merged_records, 0),
        ),
        else_=sa.null(),
    )
    return WorkspaceRevisionProjection(
        from_clause=joined,
        visible=visible,
        size_metric=size_metric,
        merged_record_count=merged_record_count,
    )


def revision_visible_from_clause(
    session: Session,
    project_id: uuid.UUID,
    unioned: sa.Subquery,
) -> tuple[sa.FromClause, sa.ColumnElement[bool] | None]:
    """Join active-revision members and return the canonical visibility rule."""

    return revision_visible_join(unioned, active_revision_members(session, project_id))


def revision_visible_join(
    unioned: sa.Subquery,
    members: WorkspaceRevisionMembership | None,
    *,
    entity_only: bool = False,
) -> tuple[sa.FromClause, sa.ColumnElement[bool] | None]:
    """``revision_visible_from_clause`` for members already read once per request."""

    if members is None:
        return unioned, None
    completions = sa.table(
        "entity_graph_effective_membership_completions", sa.column("revision_id", sa.Uuid())
    )
    persisted = sa.table(
        "entity_graph_effective_memberships",
        sa.column("revision_id", sa.Uuid()),
        sa.column("member_entity_id", sa.Uuid()),
        sa.column("canonical_entity_id", sa.Uuid()),
    )
    certified = (
        sa.select(completions.c.revision_id)
        .where(completions.c.revision_id == members.revision_id)
        .exists()
    )
    persisted_member = (
        sa.select(persisted.c.member_entity_id)
        .where(
            persisted.c.revision_id == members.revision_id,
            persisted.c.member_entity_id == unioned.c.id,
            persisted.c.canonical_entity_id != persisted.c.member_entity_id,
        )
        # Keep the indexed point lookup. Flattening this EXISTS can make an
        # ordered page scan or hash the entire revision for a handful of rows.
        .offset(0)
        .exists()
    )
    fallback_member = (
        sa.select(members.fallback.c.member_entity_id)
        .where(members.fallback.c.member_entity_id == unioned.c.id)
        .exists()
    )
    # The certificate and both alternatives share one statement snapshot, so
    # concurrent invalidation cannot leave a reader using an incomplete set.
    visible: sa.ColumnElement[bool] = sa.case(
        (certified, ~persisted_member), else_=~fallback_member
    )
    if not entity_only:
        visible = sa.or_(unioned.c.kind != AssetKind.ENTITY.value, visible)
    return unioned, visible
