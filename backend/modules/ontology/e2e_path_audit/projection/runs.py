"""Projection-run health collectors for ontology path audits."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    one,
    row_dict,
    rows,
    tenant_predicate_sql,
)


def latest_blocked_projection_scope_health(
    session: Session,
    *,
    project: Project,
    limit: int,
) -> dict[str, Any]:
    """Summarize write scopes whose latest projection run is still blocked."""

    latest_cte = f"""
        WITH latest AS (
            SELECT DISTINCT ON (
                run.source_asset_kind,
                run.source_asset_id,
                run.projector_id,
                run.write_scope
            )
                run.*
            FROM ontology_projection_runs run
            WHERE run.project_id = :project_id
              AND {tenant_predicate_sql("run")}
            ORDER BY
                run.source_asset_kind,
                run.source_asset_id,
                run.projector_id,
                run.write_scope,
                run.created_at DESC,
                run.id DESC
        ),
        classified AS (
            SELECT
                latest.*,
                CASE
                    WHEN latest.source_asset_kind = 'datatable'
                        AND data_tables.id IS NULL
                        THEN 'source_missing'
                    WHEN latest.source_asset_kind = 'datatable'
                        AND data_tables.archived_at IS NOT NULL
                        THEN 'source_archived'
                    WHEN latest.source_asset_kind = 'datatable'
                        AND coalesce(data_tables.status, '') NOT IN ('active', 'ready', 'completed')
                        THEN 'source_inactive_or_error'
                    WHEN latest.source_asset_kind = 'datatable'
                        THEN 'source_active'
                    WHEN latest.source_asset_kind = 'document'
                        AND documents.id IS NULL
                        THEN 'source_missing'
                    WHEN latest.source_asset_kind = 'document'
                        AND documents.deleted_at IS NOT NULL
                        THEN 'source_deleted'
                    WHEN latest.source_asset_kind = 'document'
                        AND documents.archived_at IS NOT NULL
                        THEN 'source_archived'
                    WHEN latest.source_asset_kind = 'document'
                        AND coalesce(documents.processing_status, '') IN (
                            'failed',
                            'skipped_permanent'
                        )
                        THEN 'source_inactive_or_error'
                    WHEN latest.source_asset_kind = 'document'
                        THEN 'source_active'
                    ELSE 'source_unknown_kind'
                END AS source_lifecycle_status
            FROM latest
            LEFT JOIN data_tables
              ON latest.source_asset_kind = 'datatable'
             AND data_tables.id = latest.source_asset_id
             AND data_tables.project_id = :project_id
             AND {tenant_predicate_sql("data_tables")}
            LEFT JOIN documents
              ON latest.source_asset_kind = 'document'
             AND documents.id = latest.source_asset_id
             AND documents.project_id = :project_id
             AND {tenant_predicate_sql("documents")}
        )
    """
    summary = row_dict(
        one(
            session,
            f"""
            {latest_cte}
            SELECT
                count(*) FILTER (WHERE status = 'blocked')::bigint
                    AS latest_blocked_write_scopes,
                count(DISTINCT source_asset_id) FILTER (WHERE status = 'blocked')::bigint
                    AS latest_blocked_source_assets,
                count(*) FILTER (
                    WHERE status = 'blocked'
                      AND source_lifecycle_status = 'source_active'
                )::bigint AS active_source_blocked_write_scopes,
                count(DISTINCT source_asset_id) FILTER (
                    WHERE status = 'blocked'
                      AND source_lifecycle_status = 'source_active'
                )::bigint AS active_source_blocked_assets,
                count(*) FILTER (
                    WHERE status = 'blocked'
                      AND source_lifecycle_status <> 'source_active'
                )::bigint AS retired_source_blocked_write_scopes,
                count(DISTINCT source_asset_id) FILTER (
                    WHERE status = 'blocked'
                      AND source_lifecycle_status <> 'source_active'
                )::bigint AS retired_source_blocked_assets,
                count(*)::bigint AS latest_write_scopes
            FROM classified
            """,
            project,
        )
    )
    grouped = [
        row_dict(row)
        for row in rows(
            session,
            f"""
            {latest_cte}
            SELECT
                coalesce(split_part(projector_id, ':', 1), '<null>') AS projector_key,
                coalesce(failure_summary, '<null>') AS failure_summary,
                count(*)::bigint AS write_scopes,
                count(DISTINCT source_asset_id)::bigint AS source_assets,
                max(created_at) AS latest_created_at
            FROM classified
            WHERE status = 'blocked'
            GROUP BY projector_key, coalesce(failure_summary, '<null>')
            ORDER BY write_scopes DESC, projector_key ASC, failure_summary ASC
            LIMIT :limit
            """,
            project,
            {"limit": limit},
        )
    ]
    by_source_lifecycle = [
        row_dict(row)
        for row in rows(
            session,
            f"""
            {latest_cte}
            SELECT
                source_asset_kind,
                source_lifecycle_status,
                coalesce(split_part(projector_id, ':', 1), '<null>') AS projector_key,
                coalesce(failure_summary, '<null>') AS failure_summary,
                count(*)::bigint AS write_scopes,
                count(DISTINCT source_asset_id)::bigint AS source_assets,
                max(created_at) AS latest_created_at
            FROM classified
            WHERE status = 'blocked'
            GROUP BY
                source_asset_kind,
                source_lifecycle_status,
                projector_key,
                coalesce(failure_summary, '<null>')
            ORDER BY write_scopes DESC, source_asset_kind ASC, projector_key ASC
            LIMIT :limit
            """,
            project,
            {"limit": limit},
        )
    ]
    active_samples = [
        row_dict(row)
        for row in rows(
            session,
            f"""
            {latest_cte}
            SELECT
                id,
                coalesce(split_part(projector_id, ':', 1), '<null>') AS projector_key,
                projector_id,
                source_asset_kind,
                source_asset_id,
                source_lifecycle_status,
                write_scope,
                failure_summary,
                metadata_json->'contract_blockers' AS contract_blockers,
                created_at,
                completed_at
            FROM classified
            WHERE status = 'blocked'
              AND source_lifecycle_status = 'source_active'
            ORDER BY created_at DESC, id DESC
            LIMIT :limit
            """,
            project,
            {"limit": limit},
        )
    ]
    retired_source_samples = [
        row_dict(row)
        for row in rows(
            session,
            f"""
            {latest_cte}
            SELECT
                id,
                coalesce(split_part(projector_id, ':', 1), '<null>') AS projector_key,
                projector_id,
                source_asset_kind,
                source_asset_id,
                source_lifecycle_status,
                write_scope,
                failure_summary,
                metadata_json->'contract_blockers' AS contract_blockers,
                created_at,
                completed_at
            FROM classified
            WHERE status = 'blocked'
              AND source_lifecycle_status <> 'source_active'
            ORDER BY created_at DESC, id DESC
            LIMIT :limit
            """,
            project,
            {"limit": limit},
        )
    ]
    return {
        "summary": summary,
        "by_failure": grouped,
        "by_source_lifecycle": by_source_lifecycle,
        "samples": active_samples,
        "retired_source_samples": retired_source_samples,
        "details_truncated": max(
            int(summary.get("active_source_blocked_write_scopes") or 0)
            - len(active_samples),
            0,
        ),
        "retired_source_details_truncated": max(
            int(summary.get("retired_source_blocked_write_scopes") or 0)
            - len(retired_source_samples),
            0,
        ),
    }


__all__ = ["latest_blocked_projection_scope_health"]
