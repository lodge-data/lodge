"""Unify project branches and remove the simulation/test execution lane.

Revision ID: 0398
Revises: 0397
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0398"
down_revision = "0397"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    op.rename_table("simulation_environments", "project_branches")

    # Every mutable project table now has one scope column. PostgreSQL keeps
    # foreign keys, indexes, and unique constraints attached across a rename.
    rows = connection.execute(
        sa.text(
            """
            SELECT table_name,
                   bool_or(column_name = 'simulation_environment_id') AS has_environment,
                   bool_or(column_name = 'test_run_id') AS has_test,
                   bool_or(column_name = 'project_branch_id') AS has_branch
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND column_name IN (
                'simulation_environment_id', 'test_run_id', 'project_branch_id'
              )
            GROUP BY table_name
            ORDER BY table_name
            """
        )
    ).mappings()
    for row in rows:
        table = _quoted(row["table_name"])
        has_environment = bool(row["has_environment"])
        has_test = bool(row["has_test"])
        has_branch = bool(row["has_branch"])
        if has_branch:
            source_columns = [
                name
                for name, present in (
                    ("simulation_environment_id", has_environment),
                    ("test_run_id", has_test),
                )
                if present
            ]
            for source in source_columns:
                connection.execute(
                    sa.text(
                        f"UPDATE {table} SET project_branch_id = COALESCE("
                        f"project_branch_id, {_quoted(source)})"
                    )
                )
                connection.execute(
                    sa.text(f"ALTER TABLE {table} DROP COLUMN {_quoted(source)} CASCADE")
                )
            continue
        if has_environment and has_test:
            mismatch = connection.execute(
                sa.text(
                    f"SELECT 1 FROM {table} WHERE simulation_environment_id IS NOT NULL "
                    "AND test_run_id IS NOT NULL "
                    "AND simulation_environment_id <> test_run_id LIMIT 1"
                )
            ).scalar()
            if mismatch:
                raise RuntimeError(f"{row['table_name']} has conflicting legacy branch scopes")
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET test_run_id = COALESCE("
                    "test_run_id, simulation_environment_id)"
                )
            )
            connection.execute(
                sa.text(f"ALTER TABLE {table} DROP COLUMN simulation_environment_id CASCADE")
            )
            connection.execute(
                sa.text(f"ALTER TABLE {table} RENAME COLUMN test_run_id TO project_branch_id")
            )
        elif has_environment:
            connection.execute(
                sa.text(
                    f"ALTER TABLE {table} RENAME COLUMN simulation_environment_id "
                    "TO project_branch_id"
                )
            )
        elif has_test:
            connection.execute(
                sa.text(f"ALTER TABLE {table} RENAME COLUMN test_run_id TO project_branch_id")
            )

    for table in (
        "project_branch_changes",
        "project_branch_commits",
        "project_branch_commit_entries",
        "project_branch_merge_runs",
    ):
        if _has_column(connection, table, "environment_id"):
            connection.execute(
                sa.text(f"ALTER TABLE {_quoted(table)} RENAME COLUMN environment_id TO branch_id")
            )

    op.add_column(
        "project_branch_changes",
        sa.Column("logical_resource_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "project_branch_commit_entries",
        sa.Column("logical_resource_id", sa.Uuid(), nullable=True),
    )
    op.execute(
        "UPDATE project_branch_changes SET logical_resource_id = resource_id "
        "WHERE logical_resource_id IS NULL"
    )
    op.execute(
        "UPDATE project_branch_commit_entries SET logical_resource_id = resource_id "
        "WHERE logical_resource_id IS NULL"
    )
    op.alter_column("project_branch_changes", "logical_resource_id", nullable=False)
    op.alter_column("project_branch_commit_entries", "logical_resource_id", nullable=False)
    op.create_index(
        "ix_project_branch_changes_logical_resource_id",
        "project_branch_changes",
        ["logical_resource_id"],
    )
    op.create_index(
        "ix_project_branch_commit_entries_logical_resource_id",
        "project_branch_commit_entries",
        ["logical_resource_id"],
    )

    op.drop_constraint(
        "ck_project_branch_merge_run_action", "project_branch_merge_runs", type_="check"
    )
    op.execute("UPDATE project_branch_merge_runs SET action = 'delete' WHERE action = 'discard'")
    op.create_check_constraint(
        "ck_project_branch_merge_run_action",
        "project_branch_merge_runs",
        "action IN ('merge','delete')",
    )
    op.drop_constraint("ck_simulation_environment_status", "project_branches", type_="check")
    op.execute("UPDATE project_branches SET status = 'deleted' WHERE status = 'discarded'")
    op.execute("UPDATE project_branches SET status = 'deleting' WHERE status = 'discarding'")
    op.create_check_constraint(
        "ck_project_branch_status",
        "project_branches",
        "status IN ('active','merging','merged','deleting','deleted','archived')",
    )

    for column in (
        "mode",
        "parent_environment_id",
        "clock_at",
        "timezone_name",
        "time_policy",
        "external_io_policy",
        "data_policy",
        "credential_policy",
        "retention_policy",
        "promotion_policy",
        "trigger_state",
        "expires_at",
    ):
        if _has_column(connection, "project_branches", column):
            connection.execute(
                sa.text(f"ALTER TABLE project_branches DROP COLUMN {_quoted(column)} CASCADE")
            )

    op.execute("DROP TABLE IF EXISTS simulation_events CASCADE")
    op.execute("DROP TABLE IF EXISTS simulation_runs CASCADE")
    op.execute("DROP TABLE IF EXISTS simulation_scenarios CASCADE")

    op.drop_index("uq_ontology_object_state_entity", table_name="ontology_object_states")
    op.create_index(
        "uq_ontology_object_state_entity",
        "ontology_object_states",
        ["tenant_id", "entity_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )

    op.add_column("notifications", sa.Column("project_branch_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_notifications_project_branch_id",
        "notifications",
        "project_branches",
        ["project_branch_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_notifications_project_branch_id",
        "notifications",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.drop_constraint(
        "uq_notification_event_user_delivery",
        "notifications",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_notification_event_user_delivery",
        "notifications",
        ["event_id", "user_id", "delivery", "project_branch_id"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    raise RuntimeError("0398 is an intentional one-way branch-runtime cutover")


def _has_column(connection, table: str, column: str) -> bool:
    return bool(
        connection.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = :table AND column_name = :column"
            ),
            {"table": table, "column": column},
        ).scalar()
    )


def _quoted(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'
