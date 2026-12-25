"""Shared relationship integrity collectors."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.sql.signatures import _transaction_is_read_only
from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    jsonb_locator_present_sql,
    one,
    row_dict,
    rows,
    tenant_join_predicate_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    ReadModelStaging,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.relationship_foreign_integrity import with_foreign_link_counts
from backend.modules.ontology.relationship_integrity_staging import (
    exact_tenant_predicate,
    stage_relationship_branch_replacements,
    stage_relationship_endpoint_entities,
    stage_relationship_endpoint_ids,
    stage_relationship_endpoint_memberships,
)
from backend.modules.ontology.relationship_type_compatibility_sql import (
    endpoint_type_mismatch_predicate_sql,
    entity_type_ancestry_cte_sql,
)


def _merge_archived_sql(prefix: str) -> str:
    """An endpoint a merge retired (``<prefix>_at``/``<prefix>_reason``).

    The gate exists to catch relationships a merge left on a retired member.
    An entity archived any other way (a person removing it, a source removal,
    a purge) keeps its relationships on purpose, reads already hide them, and
    no revision can repair them, so counting them would refuse every later
    revision of the project.
    """
    return f"({prefix}_at IS NOT NULL AND {prefix}_reason = '{ARCHIVE_REASON_MERGE}')"


def _archived_endpoint_predicate(from_prefix: str, to_prefix: str) -> str:
    return (
        f"NOT r.is_foreign AND ({_merge_archived_sql(from_prefix)}"
        f" OR {_merge_archived_sql(to_prefix)})"
    )


# A non-foreign relationship whose canonical endpoint (``f``/``t``) a merge
# retired. The audit counts these and the refusal samples them, so both read
# this one rule.
_ARCHIVED_ENDPOINT_PREDICATE = _archived_endpoint_predicate("f.archived", "t.archived")
_RAW_ARCHIVED_ENDPOINT_PREDICATE = _archived_endpoint_predicate(
    "r.raw_from_archived", "r.raw_to_archived"
)


def set_relationship_integrity_work_mem(session: Session) -> None:
    session.execute(text("SET LOCAL work_mem = '64MB'"))
    session.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))


def relationship_integrity_row(
    session: Session,
    project: Project,
    *,
    active_revision_id: uuid.UUID | None,
    memberships_staged: bool,
    projected_read_model: ReadModelStaging | None = None,
) -> Any:
    use_staged_entities = not _transaction_is_read_only(session)
    if memberships_staged:
        if active_revision_id is None:
            raise ValueError("active revision id required when staging memberships")
        stage_relationship_endpoint_memberships(
            session,
            project,
            active_revision_id=active_revision_id,
        )
        stage_relationship_branch_replacements(session, include_memberships=True)
    elif use_staged_entities:
        stage_relationship_endpoint_ids(session, project)
        stage_relationship_branch_replacements(session)
    if use_staged_entities:
        stage_relationship_endpoint_entities(
            session,
            project,
            projected_read_model=projected_read_model,
            memberships_staged=memberships_staged,
        )
    audit = one(
        session,
        _relationship_integrity_sql(
            project=project,
            include_raw_archive_check=active_revision_id is not None,
            use_revision_cte=active_revision_id is not None and not memberships_staged,
            use_staged_entities=use_staged_entities,
        ),
        project,
        {"active_revision_id": active_revision_id, **branch_scope_sql_params()},
    )
    return with_foreign_link_counts(audit, session, project)


def staged_archived_endpoint_relationships(
    session: Session,
    project: Project,
    *,
    active_revision_id: uuid.UUID,
    limit: int,
) -> list[dict[str, Any]]:
    """The first ``limit`` relationships whose canonical endpoint is archived.

    Reads the tables a ``relationship_integrity_row(memberships_staged=True)``
    call staged earlier in this transaction, so it names the edges that
    audit counted.
    """
    return [
        row_dict(row)
        for row in rows(
            session,
            _relationship_integrity_sql(
                project=project,
                include_raw_archive_check=True,
                use_revision_cte=False,
                use_staged_entities=True,
                archived_sample_limit=limit,
            ),
            project,
            {"active_revision_id": active_revision_id, **branch_scope_sql_params()},
        )
    ]


def _relationship_integrity_sql(
    *,
    project: Project,
    include_raw_archive_check: bool,
    use_revision_cte: bool,
    use_staged_entities: bool,
    archived_sample_limit: int | None = None,
) -> str:
    """The integrity audit, or with ``archived_sample_limit`` the archived-endpoint edges."""
    relationship_tenant_predicate = exact_tenant_predicate("r", project)
    # Only the sample names relationships; the audit never carries the id.
    sampling = archived_sample_limit is not None
    relationship_id_column = "r.id AS relationship_id," if sampling else ""
    canonical_relationship_id_column = "r.relationship_id," if sampling else ""
    relationship_scope_cte = f"""
        relationship_scope AS MATERIALIZED (
            SELECT
                {relationship_id_column}
                r.project_id,
                r.tenant_id,
                r.relationship_type,
                r.from_entity_id,
                r.to_entity_id,
                (
                    r.source_asset_kind IS NOT NULL
                    AND r.source_asset_id IS NOT NULL
                ) AS has_source_asset,
                {jsonb_locator_present_sql("r.source_locator")} AS has_source_locator,
                (r.projector_id IS NOT NULL) AS has_projector_id,
                -- An endpoint of another project is audited by ``foreign_link_counts``.
                (
                    r.from_entity_project_id IS NOT NULL
                    OR r.to_entity_project_id IS NOT NULL
                ) AS is_foreign
            FROM entity_relationships r
            WHERE r.project_id = :project_id
              AND {relationship_tenant_predicate}
              AND {branch_resource_overlay_predicate_sql("r", resource_kind="relationship")}
              AND r.review_status = 'accepted'
        )
    """
    revision_cte = ""
    if use_revision_cte:
        revision_cte = f"""
        relationship_endpoint_ids AS MATERIALIZED (
            SELECT from_entity_id AS entity_id FROM relationship_scope
            UNION
            SELECT to_entity_id AS entity_id FROM relationship_scope
        ),
        {
            effective_revision_membership_cte(
                revision_param="active_revision_id",
                member_entity_filter_sql=(
                    "membership.member_entity_id IN "
                    "(SELECT entity_id FROM relationship_endpoint_ids)"
                ),
            )
        },
        """
    cte_prefix = (
        "WITH RECURSIVE\n        "
        f"{relationship_scope_cte}, {entity_type_ancestry_cte_sql()}, {revision_cte}"
    )
    from_membership_join = ""
    to_membership_join = ""
    from_id = "r.from_entity_id"
    to_id = "r.to_entity_id"
    if include_raw_archive_check:
        membership_source = "effective_revision_memberships"
        if not use_revision_cte:
            membership_source = "tmp_relationship_audit_endpoint_memberships"
        if use_staged_entities:
            replacement_from_join = """
            LEFT JOIN tmp_relationship_audit_branch_replacements from_br
              ON from_br.source_entity_id = COALESCE(
                  from_m.canonical_entity_id, r.from_entity_id
              )
            """
            replacement_to_join = """
            LEFT JOIN tmp_relationship_audit_branch_replacements to_br
              ON to_br.source_entity_id = COALESCE(
                  to_m.canonical_entity_id, r.to_entity_id
              )
            """
        else:
            replacement_from_join = """
            LEFT JOIN LATERAL (
                SELECT change.resource_id AS visible_entity_id
                FROM project_branch_changes change
                WHERE change.branch_id = :current_project_branch_id
                  AND change.resource_kind = 'entity'
                  AND change.change_type IN ('updated', 'created')
                  AND (
                      change.logical_resource_id = COALESCE(
                          from_m.canonical_entity_id, r.from_entity_id
                      )
                      OR change.resource_id = COALESCE(
                          from_m.canonical_entity_id, r.from_entity_id
                      )
                  )
                ORDER BY change.updated_at DESC, change.id DESC
                LIMIT 1
            ) from_br ON TRUE
            """
            replacement_to_join = """
            LEFT JOIN LATERAL (
                SELECT change.resource_id AS visible_entity_id
                FROM project_branch_changes change
                WHERE change.branch_id = :current_project_branch_id
                  AND change.resource_kind = 'entity'
                  AND change.change_type IN ('updated', 'created')
                  AND (
                      change.logical_resource_id = COALESCE(
                          to_m.canonical_entity_id, r.to_entity_id
                      )
                      OR change.resource_id = COALESCE(
                          to_m.canonical_entity_id, r.to_entity_id
                      )
                  )
                ORDER BY change.updated_at DESC, change.id DESC
                LIMIT 1
            ) to_br ON TRUE
            """
        from_membership_join = """
            LEFT JOIN {membership_source} from_m
              ON from_m.member_entity_id = r.from_entity_id
            {replacement_from_join}
        """.format(
            membership_source=membership_source,
            replacement_from_join=replacement_from_join,
        )
        to_membership_join = """
            LEFT JOIN {membership_source} to_m
              ON to_m.member_entity_id = r.to_entity_id
            {replacement_to_join}
        """.format(
            membership_source=membership_source,
            replacement_to_join=replacement_to_join,
        )
        from_id = (
            "COALESCE(from_br.visible_entity_id, from_m.canonical_entity_id, r.from_entity_id)"
        )
        to_id = "COALESCE(to_br.visible_entity_id, to_m.canonical_entity_id, r.to_entity_id)"
    raw_archive_columns = (
        """
                raw_f.archived_at AS raw_from_archived_at,
                raw_f.archived_reason AS raw_from_archived_reason,
                raw_t.archived_at AS raw_to_archived_at,
                raw_t.archived_reason AS raw_to_archived_reason,
        """
        if include_raw_archive_check
        else ""
    )
    entity_source = (
        "tmp_relationship_audit_endpoint_entities" if use_staged_entities else "visible_entities"
    )
    if not use_staged_entities:
        cte_prefix += f"""
        visible_entities AS (
            SELECT e.* FROM entities e
            WHERE e.project_id = :project_id
              AND {exact_tenant_predicate("e", project)}
              AND {branch_resource_overlay_predicate_sql("e", resource_kind="entity")}
        ),
        """
    raw_archive_joins = (
        """
            LEFT JOIN {entity_source} raw_f
              ON raw_f.id = r.from_entity_id
             AND raw_f.project_id = r.project_id
             AND ({raw_from_tenant_join})
            LEFT JOIN {entity_source} raw_t
              ON raw_t.id = r.to_entity_id
             AND raw_t.project_id = r.project_id
             AND ({raw_to_tenant_join})
        """.format(
            entity_source=entity_source,
            raw_from_tenant_join=tenant_join_predicate_sql("raw_f", "r"),
            raw_to_tenant_join=tenant_join_predicate_sql("raw_t", "r"),
        )
        if include_raw_archive_check
        else ""
    )
    raw_archived_predicate = (
        _RAW_ARCHIVED_ENDPOINT_PREDICATE
        if include_raw_archive_check
        else _ARCHIVED_ENDPOINT_PREDICATE
    )
    raw_archive_select = f"""
            count(*) FILTER (
                WHERE {raw_archived_predicate}
            )::bigint AS raw_archived_endpoint_edges,
        """
    canonical_relationships_sql = f"""
        {cte_prefix}
        canonical_relationships AS (
            SELECT
                {canonical_relationship_id_column}
                r.project_id,
                r.tenant_id,
                r.relationship_type,
                r.from_entity_id,
                r.to_entity_id,
                r.has_source_asset,
                r.has_source_locator,
                r.has_projector_id,
                r.is_foreign,
{raw_archive_columns}
                {from_id} AS canonical_from_entity_id,
                {to_id} AS canonical_to_entity_id
            FROM relationship_scope r
{from_membership_join}
{to_membership_join}
{raw_archive_joins}
        )
    """
    if archived_sample_limit is not None:
        return f"""
        {canonical_relationships_sql}
        SELECT
            r.relationship_id,
            r.relationship_type,
            r.from_entity_id,
            r.to_entity_id,
            r.canonical_from_entity_id,
            r.canonical_to_entity_id,
            {_merge_archived_sql("f.archived")} AS canonical_from_archived,
            {_merge_archived_sql("t.archived")} AS canonical_to_archived
        FROM canonical_relationships r
        LEFT JOIN {entity_source} f ON f.id = r.canonical_from_entity_id
        LEFT JOIN {entity_source} t ON t.id = r.canonical_to_entity_id
        WHERE {_ARCHIVED_ENDPOINT_PREDICATE}
        ORDER BY r.relationship_id
        LIMIT {int(archived_sample_limit)}
        """
    return f"""
        {canonical_relationships_sql},
        canonical_relationship_groups AS (
            SELECT
                project_id,
                tenant_id,
                relationship_type,
                canonical_from_entity_id,
                canonical_to_entity_id,
                count(*)::bigint AS relationship_count
            FROM canonical_relationships
            GROUP BY
                project_id,
                tenant_id,
                relationship_type,
                canonical_from_entity_id,
                canonical_to_entity_id
        )
        SELECT
            count(*)::bigint AS audit_total_relationships,
            count(*) FILTER (WHERE r.has_source_asset)::bigint
                AS audit_source_asset_bound_relationships,
            count(*) FILTER (WHERE r.has_source_locator)::bigint
                AS audit_source_located_relationships,
            count(*) FILTER (WHERE r.has_projector_id)::bigint
                AS audit_projected_relationships,
            count(*) FILTER (
                WHERE NOT r.is_foreign AND (f.id IS NULL OR t.id IS NULL)
            )::bigint AS missing_endpoint_edges,
            count(*) FILTER (
                WHERE NOT r.is_foreign
                  AND f.id IS NOT NULL
                  AND t.id IS NOT NULL
                  AND (
                    f.project_id != r.project_id
                    OR t.project_id != r.project_id
                    OR NOT ({tenant_join_predicate_sql("f", "r")})
                    OR NOT ({tenant_join_predicate_sql("t", "r")})
                  )
            )::bigint AS cross_scope_endpoint_edges,
            count(*) FILTER (
                WHERE {_ARCHIVED_ENDPOINT_PREDICATE}
            )::bigint AS archived_endpoint_edges,
{raw_archive_select}
            count(*) FILTER (WHERE d.id IS NULL)::bigint AS undefined_relationship_type_edges,
            count(*) FILTER (
                WHERE d.id IS NOT NULL
                  AND NOT r.is_foreign
                  AND ({endpoint_type_mismatch_predicate_sql()})
            )::bigint AS endpoint_type_mismatch_edges,
            count(*) FILTER (
                WHERE r.canonical_from_entity_id = r.canonical_to_entity_id
                  AND r.relationship_type != 'specialization_of'
            )::bigint AS canonical_self_loop_edges,
            (
                SELECT count(*)::bigint
                FROM canonical_relationship_groups duplicate_group
                WHERE duplicate_group.relationship_count > 1
            ) AS duplicate_canonical_relationship_groups,
            (
                SELECT COALESCE(sum(duplicate_group.relationship_count - 1), 0)::bigint
                FROM canonical_relationship_groups duplicate_group
                WHERE duplicate_group.relationship_count > 1
            ) AS duplicate_canonical_relationship_edges
        FROM canonical_relationships r
        LEFT JOIN {entity_source} f ON f.id = r.canonical_from_entity_id
        LEFT JOIN {entity_source} t ON t.id = r.canonical_to_entity_id
        LEFT JOIN relationship_type_definitions d
          ON d.project_id = r.project_id
         AND d.name = r.relationship_type
         AND ({tenant_join_predicate_sql("d", "r")})
         AND d.deprecated_at IS NULL
        """


__all__ = [
    "relationship_integrity_row",
    "set_relationship_integrity_work_mem",
    "stage_relationship_branch_replacements",
    "staged_archived_endpoint_relationships",
    "stage_relationship_endpoint_memberships",
]
