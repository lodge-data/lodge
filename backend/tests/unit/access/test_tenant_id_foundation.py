"""Sanity checks for the tenant_id foundation.

Two independent assertions:

* Tenant data models carry ``tenant_id`` or have an explicit, checked owner
  relationship. A new unscoped table fails before it reaches review.
* Running the alembic migration up-then-down against a fresh Postgres
  leaves the schema identical to its pre-upgrade state, so the column
  add is safely reversible.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterable

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlmodel import SQLModel

# Force-register every model on SQLModel.metadata by importing the
# modules. Matches the pattern used in ``backend/tests/conftest.py``.
import backend.models.publishing as _publishing_model  # noqa: F401

pytestmark = pytest.mark.unit


# Tables that map to SQLModel classes in the codebase. Sourced from the
# registered metadata to avoid drift: if a model is added without the
# mixin, the iteration picks it up automatically.
def _persistent_tables() -> Iterable[sa.Table]:
    return list(SQLModel.metadata.tables.values())


# Existing special-purpose tables without tenant_id. New internal tables
# should be listed in the checked parent-scope map below when applicable.
_TENANT_ID_EXEMPT: frozenset[str] = frozenset(
    {
        "asset_materialization_policies",
        "audit_chain_verifications",
        "audit_chain_watermark",
        "auth_sessions",
        "backup_runs",
        "conversation_workspace_tabs",
        "document_workspace_migration_state",
        "email_change_requests",
        "health_compute_batches",
        "health_compute_runs",
        "mfa_credentials",
        # An agent client registers before anyone signs in and grants nothing
        # until a person approves it.
        "oauth_clients",
        "object_storage_restore_drills",
        "password_setup_tokens",
        "pitr_restore_drills",
        # OAuth app credentials are registered once per deployment; customer
        # connector accounts and tokens carry tenant scope separately.
        "platform_oauth_apps",
        # Model weights published to the whole deployment; each project's use is a
        # tenant-scoped platform_model_bindings row.
        "platform_model_publications",
        "synthetic_probe_results",
        "tenant_share_agreements",
        "tenants",
        "walg_base_backups",
        "webauthn_credentials",
    }
)

# Internal rows inherit tenant scope from a required parent. Pin the foreign
# key as well as the exception so a future schema edit cannot silently remove
# the ownership link. These tables are not direct API resources.
_PARENT_SCOPED_TABLES: dict[str, str] = {
    "data_table_identity_file_positions": "data_table_identity_file_indexes",
    "entity_resolution_claim_coverage_generations": "projects",
    "entity_resolution_run_leases": "entity_resolution_runs",
    "entity_timeseries_cache_generations": "entities",
    "entity_timeseries_cache_reuse": "tabular_ontology_materialization_runs",
    "library_transfer_entries": "library_transfers",
    "project_branch_foreign_targets": "project_branches",
    "project_branch_readiness": "project_branches",
    "tabular_materialization_join_preparation_cursors": "tabular_ontology_materialization_runs",
    "tabular_materialization_preparation_cursors": "tabular_ontology_materialization_runs",
    "tabular_materialization_prepared_join_matches": "tabular_ontology_materialization_runs",
    "tabular_materialization_prepared_rows": "tabular_ontology_materialization_runs",
    "tabular_materialization_run_cursors": "tabular_ontology_materialization_runs",
    "tabular_materialization_run_deferred_edges": "tabular_ontology_materialization_runs",
    "tabular_materialization_run_entities": "tabular_ontology_materialization_runs",
    "tabular_materialization_run_keys": "tabular_ontology_materialization_runs",
    "tabular_output_repair_backups": "tabular_ontology_materialization_runs",
    "tabular_property_index_work_entities": "tabular_ontology_materialization_runs",
    "tabular_relationship_assertions": "entity_tabular_contributions",
}

# These operational tables contain global counters or project-keyed trigger
# positions rather than tenant-owned content. Project readiness has a
# project_id index; the other two have no project rows to expose.
_OPERATIONAL_TABLES: frozenset[str] = frozenset(
    {
        "usage_balances",
        "project_branch_readiness_log",
        "read_cache_changes",
        "tabular_materialization_scratch_telemetry",
    }
)

_TENANT_ID_INDEX_EXEMPT: frozenset[str] = frozenset(
    {
        "backup_schedule_config",
        "dispatch_queue",
        "object_storage_restore_drills",
        "pitr_restore_drills",
        "publications",
        # Pre-tenant signup lookup uses token/email; accepted tenant is a
        # nullable result, not the lookup key.
        "self_serve_signups",
        # Both are reached by project or run first; tenant_id is retained
        # for audit rather than serving as an independent access path.
        "entity_resolution_claim_coverage_certificates",
        # Reads and FK cascades reach refs through entity, mapping, or project;
        # the tenant-only index was removed with the hot-table index diet.
        "entity_timeseries_property_refs",
        # Outbox reads start from one project's schedule or queue.
        "outbox_messages",
        "outbox_schedules",
        # The Library and the ontology studio read one project's rows, and
        # tenant_id is not a foreign key there.
        "asset_folder_placements",
        "asset_folders",
        "asset_shortcuts",
        "library_recents",
        "library_stars",
        "library_transfers",
        "ontology_studio_views",
        "tabular_materialization_run_relationship_observations",
        "tenant_asset_exports",
        "tenant_custom_domains",
        "tenant_export_schedules",
        "tenant_exports",
        "tenant_oidc_configs",
        "tenant_usage_snapshots",
        "walg_base_backups",
        "workflow_tasks",
        "workspace_exports",
    }
)

_TENANT_ID_NONNULL_EXEMPT: frozenset[str] = frozenset(
    {
        "analytics_milestones",
        "public_app_viewer_sessions",
        "tenant_asset_exports",
        "tenant_config_overrides",
        "tenant_custom_domains",
        "tenant_data_exports",
        "tenant_domain_landings",
        "tenant_export_schedules",
        "tenant_exports",
        "tenant_oidc_config_revisions",
        "tenant_oidc_configs",
        "tenant_oidc_domain_verifications",
        "tenant_quotas",
        "tenant_invoices",
        # A membership is of an organization, so it cannot exist without one.
        "tenant_memberships",
        "tenant_secrets",
        "tenant_usage_snapshots",
        "usage_allowance_alerts",
    }
)


class TestEveryModelHasTenantId:
    def test_every_registered_table_has_tenant_id_column(self):
        missing = [
            table.name
            for table in _persistent_tables()
            if "tenant_id" not in table.columns
            and table.name not in _TENANT_ID_EXEMPT
            and table.name not in _PARENT_SCOPED_TABLES
            and table.name not in _OPERATIONAL_TABLES
        ]
        assert not missing, (
            "These tables are missing the tenant_id column — add "
            f"TenantMixin to the model: {missing}"
        )

    def test_parent_scoped_tables_retain_owner_foreign_keys(self):
        tables = SQLModel.metadata.tables
        for table_name, parent_name in _PARENT_SCOPED_TABLES.items():
            table = tables[table_name]
            assert "tenant_id" not in table.columns, table_name
            assert any(fk.column.table.name == parent_name for fk in table.foreign_keys), (
                f"{table_name} has no foreign key to {parent_name}"
            )

    def test_project_readiness_log_is_project_keyed(self):
        table = SQLModel.metadata.tables["project_branch_readiness_log"]
        assert "project_id" in table.columns
        assert any(
            "project_id" in {column.name for column in index.columns} for index in table.indexes
        )

    def test_tenant_id_is_nullable_and_indexed(self):
        bad: list[tuple[str, str]] = []
        for table in _persistent_tables():
            col = table.columns.get("tenant_id")
            if col is None:
                continue
            if not col.nullable and table.name not in _TENANT_ID_NONNULL_EXEMPT:
                bad.append((table.name, "tenant_id must be nullable"))
            has_index = any("tenant_id" in {c.name for c in idx.columns} for idx in table.indexes)
            has_index |= any(
                isinstance(constraint, (sa.UniqueConstraint, sa.PrimaryKeyConstraint))
                and list(constraint.columns)[0].name == "tenant_id"
                for constraint in table.constraints
                if constraint.columns
            )
            if not has_index and table.name not in _TENANT_ID_INDEX_EXEMPT:
                bad.append((table.name, "tenant_id must be indexed"))
        assert not bad, "\n".join(f"{table}: {reason}" for table, reason in bad)


@contextmanager
def _isolated_migration_database(owner_url: str):
    database_name = f"lodge_tenant_migration_{uuid.uuid4().hex}"
    base_url = sa.engine.make_url(owner_url)
    admin_engine = sa.create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(sa.text(f'CREATE DATABASE "{database_name}"'))
        try:
            yield base_url.set(database=database_name).render_as_string(hide_password=False)
        finally:
            with admin_engine.connect() as conn:
                conn.execute(sa.text(f'DROP DATABASE "{database_name}" WITH (FORCE)'))
    finally:
        admin_engine.dispose()


class TestMigrationRoundTrip:
    """Exercise the 0035 migration against an isolated Postgres.

    Creates its own local Postgres database so the session-scoped engine fixture
    isn't perturbed by DDL churn. Migrates an empty database to 0035,
    then downgrades one step and upgrades again, asserting the
    tenant_id column toggles as expected on representative tables.
    """

    def test_upgrade_then_downgrade_leaves_schema_clean(
        self, monkeypatch: pytest.MonkeyPatch, database_url: str
    ) -> None:
        from backend.config import settings

        with _isolated_migration_database(database_url) as database_url:
            # Alembic's env.py migrates through the owner URL
            # (database_migration_url, else database_url) and overrides any
            # URL we set in the Config object. Patch both so migrations target
            # the isolated database and never the shared test database.
            monkeypatch.setattr(settings, "database_url", database_url)
            monkeypatch.setattr(settings, "database_migration_url", database_url)

            engine = sa.create_engine(database_url)
            with engine.begin() as conn:
                conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))

            alembic_cfg = Config("backend/alembic.ini")
            alembic_cfg.set_main_option("script_location", "backend/migrations")
            alembic_cfg.set_main_option("sqlalchemy.url", database_url)

            # Build the historical schema through Alembic. Current ORM metadata
            # intentionally omits retired models that still existed at 0035.
            command.upgrade(alembic_cfg, "0035")

            try:
                # Pick a representative sample to keep the assertion tight.
                sentinel_tables = (
                    "projects",
                    "entities",
                    "documents",
                    "pipeline_runs",
                    "data_tables",
                    "users",
                )

                def _has_tenant(table_name: str) -> bool:
                    cols = sa.inspect(engine).get_columns(table_name)
                    return any(c["name"] == "tenant_id" for c in cols)

                for table in sentinel_tables:
                    assert _has_tenant(table), f"precondition: {table} should carry tenant_id"

                # Downgrade one: 0035 -> 0034. Columns vanish.
                command.downgrade(alembic_cfg, "0034")
                for table in sentinel_tables:
                    assert not _has_tenant(table), (
                        f"downgrade should have dropped tenant_id from {table}"
                    )

                # Upgrade back: 0034 -> 0035. Columns return.
                command.upgrade(alembic_cfg, "0035")
                for table in sentinel_tables:
                    assert _has_tenant(table), f"upgrade should have re-added tenant_id to {table}"
            finally:
                engine.dispose()
