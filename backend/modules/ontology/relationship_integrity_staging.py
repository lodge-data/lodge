"""Staging tables for the relationship integrity audit.

The audit joins relationship endpoints to temporary snapshots of the project's
entity memberships, branch replacements and entities, so a large project pays
for each lookup once. ``relationship_integrity_read`` owns the audit statement.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    ReadModelStaging,
    projected_archive_state,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def exact_tenant_predicate(alias: str, project: Project) -> str:
    suffix = "IS NULL" if project.tenant_id is None else "= :tenant_id"
    return f"{alias}.tenant_id {suffix}"


def stage_relationship_endpoint_memberships(
    session: Session,
    project: Project,
    *,
    active_revision_id: uuid.UUID,
) -> None:
    direct_revision_memberships = _revision_has_no_effective_parent(
        session,
        active_revision_id=active_revision_id,
    )
    stage_relationship_endpoint_ids(session, project)
    if direct_revision_memberships:
        membership_source_sql = """
            SELECT membership.canonical_entity_id, membership.member_entity_id
            FROM entity_graph_revision_memberships membership
            JOIN tmp_relationship_audit_endpoint_ids endpoint
              ON endpoint.entity_id = membership.member_entity_id
            WHERE membership.revision_id = :active_revision_id
              AND membership.membership_status = 'merged'
              AND membership.canonical_entity_id IS NOT NULL
              AND membership.canonical_entity_id != membership.member_entity_id
        """
        with_prefix = ""
    else:
        membership_source_sql = """
            SELECT member_entity_id, canonical_entity_id
            FROM effective_revision_memberships
        """
        with_prefix = "WITH RECURSIVE"
    revision_cte_sql = (
        ""
        if direct_revision_memberships
        else f"""
            {
            effective_revision_membership_cte(
                revision_param="active_revision_id",
                member_entity_filter_sql=(
                    "membership.member_entity_id IN "
                    "(SELECT entity_id FROM tmp_relationship_audit_endpoint_ids)"
                ),
            )
        }
        """
    )
    session.execute(text("DROP TABLE IF EXISTS tmp_relationship_audit_endpoint_memberships"))
    session.execute(
        text(
            f"""
            CREATE TEMPORARY TABLE tmp_relationship_audit_endpoint_memberships AS
            {with_prefix}
            {revision_cte_sql}
            {membership_source_sql}
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "active_revision_id": active_revision_id,
        },
    )
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX tmp_relationship_audit_endpoint_memberships_pk
            ON tmp_relationship_audit_endpoint_memberships (member_entity_id)
            """
        )
    )
    session.execute(text("ANALYZE tmp_relationship_audit_endpoint_memberships"))


def stage_relationship_endpoint_ids(session: Session, project: Project) -> None:
    relationship_tenant_predicate = exact_tenant_predicate("r", project)
    session.execute(text("DROP TABLE IF EXISTS tmp_relationship_audit_endpoint_ids"))
    session.execute(
        text(
            f"""
            CREATE TEMPORARY TABLE tmp_relationship_audit_endpoint_ids AS
            SELECT r.from_entity_id AS entity_id
            FROM entity_relationships r
            WHERE r.project_id = :project_id
              AND {relationship_tenant_predicate}
              AND {branch_resource_overlay_predicate_sql("r", resource_kind="relationship")}
            UNION
            SELECT r.to_entity_id AS entity_id
            FROM entity_relationships r
            WHERE r.project_id = :project_id
              AND {relationship_tenant_predicate}
              AND {branch_resource_overlay_predicate_sql("r", resource_kind="relationship")}
            """
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id, **branch_scope_sql_params()},
    )
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX tmp_relationship_audit_endpoint_ids_pk
            ON tmp_relationship_audit_endpoint_ids (entity_id)
            """
        )
    )
    session.execute(text("ANALYZE tmp_relationship_audit_endpoint_ids"))


def stage_relationship_branch_replacements(
    session: Session,
    *,
    include_memberships: bool = False,
) -> None:
    """Map replaced Main entity IDs to the branch-visible copy.

    A branch overlay hides Main entity rows that have a working-tree
    replacement. Relationships copied from Main can still name the hidden
    Main id. Remap those endpoints onto the live branch entity so activation
    does not treat a visible coaches_team (or any) edge as missing.
    """

    scope_sql = "SELECT entity_id FROM tmp_relationship_audit_endpoint_ids"
    if include_memberships:
        scope_sql += """
            UNION SELECT canonical_entity_id FROM tmp_relationship_audit_endpoint_memberships
            UNION SELECT member_entity_id FROM tmp_relationship_audit_endpoint_memberships
        """
    session.execute(text("DROP TABLE IF EXISTS tmp_relationship_audit_branch_replacements"))
    session.execute(
        text(
            """
            CREATE TEMPORARY TABLE tmp_relationship_audit_branch_replacements (
                source_entity_id uuid PRIMARY KEY,
                visible_entity_id uuid NOT NULL
            )
            """
        )
    )
    session.execute(
        text(
            f"""
            INSERT INTO tmp_relationship_audit_branch_replacements (
                source_entity_id, visible_entity_id
            )
            SELECT DISTINCT ON (change.logical_resource_id)
                change.logical_resource_id,
                change.resource_id
            FROM project_branch_changes change
            WHERE change.branch_id = :current_project_branch_id
              AND change.resource_kind = 'entity'
              AND change.change_type IN ('updated', 'created')
              AND (
                  change.logical_resource_id IN ({scope_sql})
                  OR change.resource_id IN ({scope_sql})
              )
            ORDER BY change.logical_resource_id, change.updated_at DESC, change.id DESC
            ON CONFLICT DO NOTHING
            """
        ),
        branch_scope_sql_params(),
    )
    session.execute(
        text(
            """
            INSERT INTO tmp_relationship_audit_branch_replacements (
                source_entity_id, visible_entity_id
            )
            SELECT visible_entity_id, visible_entity_id
            FROM tmp_relationship_audit_branch_replacements
            ON CONFLICT DO NOTHING
            """
        )
    )
    session.execute(text("ANALYZE tmp_relationship_audit_branch_replacements"))


def stage_relationship_endpoint_entities(
    session: Session,
    project: Project,
    *,
    projected_read_model: ReadModelStaging | None = None,
    memberships_staged: bool = False,
) -> None:
    """Snapshot the project's entities for the audit.

    With ``projected_read_model`` the snapshot carries ``archived_at`` as the
    staged rewrite will leave it, so activation can audit before rewriting a
    single entity row and a doomed revision fails in seconds, not after the
    whole table.
    """

    endpoint_ids = "SELECT entity_id FROM tmp_relationship_audit_endpoint_ids"
    if memberships_staged:
        endpoint_ids += (
            " UNION SELECT canonical_entity_id FROM tmp_relationship_audit_endpoint_memberships"
        )
    endpoint_ids += (
        " UNION SELECT visible_entity_id FROM tmp_relationship_audit_branch_replacements"
    )
    entity_tenant_predicate = exact_tenant_predicate("e", project)
    archived_at_sql = "e.archived_at"
    archived_reason_sql = "e.archived_reason"
    projected_joins = ""
    params: dict[str, Any] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        **branch_scope_sql_params(),
    }
    if projected_read_model is not None:
        # A live branch copy is not retired just because it is a member of
        # the hidden Main row it replaces. It is still unarchived when this
        # activation makes it canonical or releases it, as the rewrite does
        # for any row the branch owns.
        projected = projected_archive_state(
            projected_read_model,
            not_archived_sql="replacement_live.visible_entity_id IS NOT NULL",
        )
        archived_at_sql = projected.archived_at
        archived_reason_sql = projected.archived_reason
        projected_joins = (
            projected.joins
            + """
            LEFT JOIN tmp_relationship_audit_branch_replacements replacement_live
              ON replacement_live.visible_entity_id = e.id
             AND replacement_live.source_entity_id = replacement_live.visible_entity_id
            """
        )
        params["projected_archived_at"] = projected_read_model.archived_at
    session.execute(text("DROP TABLE IF EXISTS tmp_relationship_audit_endpoint_entities"))
    session.execute(
        text(
            f"""
            CREATE TEMP TABLE tmp_relationship_audit_endpoint_entities
            ON COMMIT DROP
            AS
            SELECT e.id, e.project_id, e.tenant_id,
                   ({archived_at_sql}) AS archived_at,
                   ({archived_reason_sql}) AS archived_reason,
                   e.entity_type
            FROM entities e
            JOIN ({endpoint_ids}) endpoint ON endpoint.entity_id = e.id
            {projected_joins}
            WHERE e.project_id = :project_id
              AND {entity_tenant_predicate}
              AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
            """
        ),
        params,
    )
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX tmp_relationship_audit_endpoint_entities_pk
            ON tmp_relationship_audit_endpoint_entities (id)
            """
        )
    )
    session.execute(text("ANALYZE tmp_relationship_audit_endpoint_entities"))


def _revision_has_no_effective_parent(
    session: Session,
    *,
    active_revision_id: uuid.UUID,
) -> bool:
    row = (
        session.execute(
            text(
                """
            SELECT parent.id AS parent_revision_id,
                   parent.parent_revision_id AS grandparent_revision_id,
                   count(parent_membership.id)::bigint AS parent_membership_rows
            FROM entity_graph_revisions revision
            LEFT JOIN entity_graph_revisions parent
              ON parent.id = revision.parent_revision_id
            LEFT JOIN entity_graph_revision_memberships parent_membership
              ON parent_membership.revision_id = parent.id
             AND parent_membership.membership_status = 'merged'
             AND parent_membership.canonical_entity_id IS NOT NULL
            WHERE revision.id = :active_revision_id
            GROUP BY parent.id, parent.parent_revision_id
            """
            ),
            {"active_revision_id": active_revision_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return False
    if row["parent_revision_id"] is None:
        return True
    return row["grandparent_revision_id"] is None and int(row["parent_membership_rows"] or 0) == 0


__all__ = [
    "exact_tenant_predicate",
    "stage_relationship_branch_replacements",
    "stage_relationship_endpoint_entities",
    "stage_relationship_endpoint_ids",
    "stage_relationship_endpoint_memberships",
]
