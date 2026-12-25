"""Index every column that references a user, so deleting a user stays cheap.

232 foreign keys reference ``users``. Deleting a user makes Postgres check each
one: ON DELETE SET NULL and CASCADE look for the referencing rows to change,
NO ACTION and RESTRICT look for any referencing row to refuse the delete. Each
check is ``WHERE <column> = $1`` on the child table, and 138 of those columns
led no index, so every check was a sequential scan. That meant
reading ``entity_identifier_claims``, ``project_branch_changes`` (twice),
``asset_edges`` and the rest for every user deleted: on a large database
``DELETE /api/admin/users/{id}`` hit the 55 s request ceiling every time, even
for a user who owned no rows at all.

Each index is partial on ``<column> IS NOT NULL``. These are actor columns and
mostly NULL, so the index holds only the rows that name someone, and it still
serves the check: ``<column> = $1`` implies the predicate.

Builds run CONCURRENTLY so writers keep going. A build waits on transactions
older than itself, and materialization transactions are long, so builds
use the long lock ceiling; a build that still times out leaves the deploy to
retry, and ``ensure_index_concurrently`` replaces the invalid leftover.

``backend/tests/contracts/architecture/test_user_fks_are_indexed.py`` keeps
every future reference to ``users`` indexed.

Revision ID: 0912_users_fk_indexes
Revises: 0911_read_input_observed_changes
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0912_users_fk_indexes"
down_revision = "0911_read_input_observed_changes"
branch_labels = None
depends_on = None

# The alembic logger reaches the deploy log; the root logger is WARN.
logger = logging.getLogger("alembic.runtime.migration")

#: Every column that referenced ``users`` with no index leading on it, keyed by
#: table (``schema.table`` outside ``public``). Read from ``pg_constraint`` on
#: a freshly migrated database.
USER_REFERENCES: dict[str, tuple[str, ...]] = {
    "lodge_private.marking_source_transfers": ("actor_id",),
    "lodge_private.pipeline_snapshot_evidence": ("actor_id",),
    "agent_engagements": ("created_by", "updated_by"),
    "agent_search_explorations": ("user_id",),
    "alert_channels": ("created_by",),
    "asset_edge_corrections": ("created_by",),
    "asset_edge_snapshots": ("created_by",),
    "asset_edge_type_definitions": ("created_by",),
    "asset_edges": ("created_by",),
    "asset_folders": ("created_by",),
    "asset_materialization_policies": ("created_by", "updated_by"),
    "asset_shortcuts": ("created_by",),
    "audit_chain_verifications": ("actor_user_id",),
    "backup_runs": ("actor_user_id",),
    "backup_schedule_config": ("updated_by",),
    "connector_sync_previews": ("requested_by",),
    "data_analysis_notebook_runs": ("triggered_by_user_id",),
    "data_analysis_notebook_schedules": ("created_by_user_id",),
    "data_table_restore_runs": ("requested_by",),
    "document_consents": ("created_by",),
    "entity_embedding_reconcile_runs": ("created_by",),
    "entity_graph_revisions": ("activated_by", "created_by"),
    "entity_identifier_claims": ("revoked_by",),
    "entity_merge_history": ("merged_by",),
    "entity_resolution_contracts": ("created_by", "updated_by"),
    "entity_resolution_decisions": ("decided_by",),
    "entity_resolution_runs": ("created_by",),
    "entity_timeseries_observations": ("actor_id",),
    "entity_tombstones": ("actor_id",),
    "entity_type_definitions": ("created_by",),
    "external_apps": ("created_by", "revoked_by"),
    "function_preview_runs": ("requested_by",),
    "functions": ("created_by",),
    "geo_raster_overlays": ("created_by",),
    "geo_space_time_search_runs": ("created_by",),
    "geographic_workspace_entities": ("created_by",),
    "guest_consents": ("granted_by_user_id", "revoked_by_user_id"),
    "guest_guardianships": ("created_by",),
    "guests": ("created_by", "suspended_by"),
    "health_compute_runs": ("requested_by",),
    "ingestion_jobs": ("started_by",),
    "library_recents": ("user_id",),
    "library_stars": ("user_id",),
    "managed_pipeline_backfills": ("requested_by",),
    "managed_pipeline_definition_versions": ("created_by",),
    "managed_pipeline_runs": ("actor_id",),
    "managed_pipeline_writeback_effects": ("approved_by", "cancelled_by"),
    "model_bundle_jobs": ("requested_by",),
    "model_card_revisions": ("approved_by", "created_by"),
    "model_compute_policies": ("updated_by",),
    "model_compute_profiles": ("created_by",),
    "model_dataset_links": ("created_by",),
    "model_deployments": ("requested_by",),
    "model_inference_policies": ("updated_by",),
    "model_inference_requests": ("requested_by",),
    "model_qualification_runs": ("cancel_requested_by", "requested_by"),
    "model_releases": ("released_by",),
    "model_runtime_preferences": ("updated_by",),
    "model_serving_profiles": ("created_by",),
    "model_versions": ("approved_by", "created_by"),
    "network_workspace_entities": ("created_by",),
    "object_storage_restore_drills": ("actor_user_id",),
    "ontology_extraction_batches": ("actor_id",),
    "ontology_extraction_reviews": ("decided_by",),
    "ontology_graph_fact_proposals": ("decided_by", "proposed_by"),
    "ontology_operation_events": ("actor_user_id",),
    "ontology_operation_runs": ("approved_by", "executed_by", "proposed_by"),
    "ontology_operation_type_definitions": ("created_by",),
    "ontology_projection_policies": ("created_by", "updated_by"),
    "ontology_projection_runs": ("actor_id",),
    "ontology_snapshots": ("captured_by",),
    "ontology_studio_views": ("user_id",),
    "ontology_vocabulary_decisions": ("decided_by",),
    "operational_rules": ("created_by",),
    "pending_user_invitations": ("consumed_by_user_id",),
    "pitr_restore_drills": ("actor_user_id",),
    "platform_model_publications": ("published_by",),
    "principal_record_links": ("linked_by",),
    "project_artifact_recoveries": ("requested_by",),
    "project_branch_changes": ("created_by", "staged_by"),
    "project_branch_commits": ("created_by",),
    "project_branch_merge_runs": ("requested_by",),
    "project_branches": ("created_by", "merged_by", "proposed_by"),
    "project_tenant_reassignment_runs": ("cancel_requested_by", "requested_by"),
    "public_app_access_policies": ("updated_by",),
    "public_app_bundles": ("created_by",),
    "public_app_publications": ("published_by", "revoked_by"),
    "publication_evidence_documents": ("added_by",),
    "publication_source_projects": ("added_by", "approved_by", "revoked_by"),
    "published_datasets": ("published_by",),
    "relationship_type_definitions": ("created_by",),
    "reports": ("created_by", "updated_by"),
    "scim_group_role_mappings": ("created_by",),
    "self_serve_signups": ("user_id",),
    "site_model_versions": ("created_by",),
    "spatial_frame_transform_reviews": ("reviewer_id",),
    "spatial_world_snapshots": ("captured_by",),
    "tabular_ontology_mapping_purge_runs": ("cancel_requested_by", "requested_by"),
    "tabular_ontology_mappings": ("approved_by", "automatic_refresh_paused_by"),
    "tabular_ontology_materialization_runs": ("actor_id",),
    "tabular_ontology_proposals": ("created_by",),
    "tenant_export_schedules": ("updated_by",),
    "tenant_exports": ("actor_user_id",),
    "tenant_quotas": ("created_by",),
    "tenant_secrets": ("created_by_user_id",),
    "tenant_share_agreements": ("granted_by_user_id", "revoked_by_user_id"),
    "transform_approval_proposals": ("decided_by", "proposed_by"),
    "transforms": ("published_by",),
    "usage_events": ("user_id",),
    "walg_base_backups": ("actor_user_id",),
    "workflow_agent_tasks": ("created_by",),
}


def index_name(table: str, column: str) -> str:
    """``ix_<table>_<column>_fk``; the longest is 61 characters, under the 63 limit."""
    return f"ix_{table}_{column}_fk"


def _indexes() -> Iterator[tuple[str, str, str, str]]:
    """Yield ``(schema, table, column, index name)`` for every reference."""
    for qualified, columns in USER_REFERENCES.items():
        schema, _, table = qualified.rpartition(".")
        for column in columns:
            yield schema or "public", table, column, index_name(table, column)


def upgrade() -> None:
    for schema, table, column, name in _indexes():
        started = time.monotonic()
        ensure_index_concurrently(
            op,
            index_name=name,
            table_name=table,
            schema=schema,
            columns=[column],
            where=sa.text(f"{column} IS NOT NULL"),
            expected_fragments=(
                f"on {schema}.{table} using btree ({column})",
                f"where ({column} is not null)",
            ),
            unexpected_fragments=("unique index",),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        )
        logger.info("%s.%s ready in %.1fs", schema, name, time.monotonic() - started)


def downgrade() -> None:
    for schema, _table, _column, name in _indexes():
        drop_index_concurrently(op, name, schema=schema)
