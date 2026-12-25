"""Rename pipeline workflow operations to functions.

The operational ontology owns Operations (user-facing Actions).  The reusable
code assets that can implement an Action or a pipeline node are Functions.
This migration changes both the relational names and the persisted JSON
references so existing definitions, runs, and lineage descriptors remain
readable after the vocabulary cutover.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0451"
down_revision: Union[str, None] = "0450"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_FORWARD_INDEX_RENAMES = (
    ("ix_workflow_operations_archived_at", "ix_functions_archived_at"),
    ("ix_workflow_operations_project", "ix_functions_project"),
    ("ix_workflow_operations_project_id", "ix_functions_project_id"),
    ("ix_workflow_operations_tenant_id", "ix_functions_tenant_id"),
    ("ix_workflow_operations_project_branch_id", "ix_functions_project_branch_id"),
    ("ix_workflow_operations_branch", "ix_functions_branch"),
    ("uq_workflow_operations_project_name_active", "uq_functions_project_name_active"),
    (
        "ix_workflow_operation_run_manifests_operation",
        "ix_function_run_manifests_function",
    ),
    (
        "ix_workflow_operation_run_manifests_operation_id",
        "ix_function_run_manifests_function_id",
    ),
    (
        "ix_workflow_operation_run_manifests_project_id",
        "ix_function_run_manifests_project_id",
    ),
    (
        "ix_workflow_operation_run_manifests_project_branch_id",
        "ix_function_run_manifests_project_branch_id",
    ),
    (
        "ix_workflow_operation_run_manifests_run_node",
        "ix_function_run_manifests_run_node",
    ),
    (
        "ix_workflow_operation_run_manifests_run_node_id",
        "ix_function_run_manifests_run_node_id",
    ),
    (
        "ix_workflow_operation_run_manifests_tenant_id",
        "ix_function_run_manifests_tenant_id",
    ),
    ("ix_workflow_op_manifests_branch", "ix_function_run_manifests_branch"),
    (
        "ix_workflow_package_access_requests_package",
        "ix_function_package_access_requests_package",
    ),
    (
        "ix_workflow_package_access_requests_project_id",
        "ix_function_package_access_requests_project_id",
    ),
    (
        "ix_workflow_package_access_requests_requested_by",
        "ix_function_package_access_requests_requested_by",
    ),
    (
        "ix_workflow_package_access_requests_reviewed_by",
        "ix_function_package_access_requests_reviewed_by",
    ),
    (
        "ix_workflow_package_access_requests_tenant_id",
        "ix_function_package_access_requests_tenant_id",
    ),
    (
        "ix_workflow_package_access_requests_tenant_status",
        "ix_function_package_access_requests_tenant_status",
    ),
)

_CONSTRAINT_RENAMES = (
    ("functions", "workflow_operations_pkey", "functions_pkey"),
    ("functions", "fk_workflow_operations_branch", "fk_functions_branch"),
    (
        "functions",
        "workflow_operations_created_by_fkey",
        "functions_created_by_fkey",
    ),
    (
        "functions",
        "workflow_operations_project_id_fkey",
        "functions_project_id_fkey",
    ),
    (
        "function_run_manifests",
        "workflow_operation_run_manifests_pkey",
        "function_run_manifests_pkey",
    ),
    (
        "function_run_manifests",
        "workflow_operation_run_manifests_operation_id_fkey",
        "function_run_manifests_function_id_fkey",
    ),
    (
        "function_run_manifests",
        "workflow_operation_run_manifests_project_id_fkey",
        "function_run_manifests_project_id_fkey",
    ),
    (
        "function_run_manifests",
        "workflow_operation_run_manifests_run_node_id_fkey",
        "function_run_manifests_run_node_id_fkey",
    ),
    (
        "function_run_manifests",
        "fk_workflow_op_manifests_branch",
        "fk_function_run_manifests_branch",
    ),
    (
        "function_package_access_requests",
        "workflow_package_access_requests_pkey",
        "function_package_access_requests_pkey",
    ),
    (
        "function_package_access_requests",
        "ck_workflow_package_access_request_status",
        "ck_function_package_access_request_status",
    ),
    (
        "function_package_access_requests",
        "workflow_package_access_requests_project_id_fkey",
        "function_package_access_requests_project_id_fkey",
    ),
    (
        "function_package_access_requests",
        "workflow_package_access_requests_requested_by_fkey",
        "function_package_access_requests_requested_by_fkey",
    ),
    (
        "function_package_access_requests",
        "workflow_package_access_requests_reviewed_by_fkey",
        "function_package_access_requests_reviewed_by_fkey",
    ),
)


def _rename_index(old: str, new: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
            IF to_regclass('{old}') IS NOT NULL THEN
                ALTER INDEX {old} RENAME TO {new};
            END IF;
        END $$
        """
    )


def _rename_constraint(table: str, old: str, new: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = '{table}'::regclass AND conname = '{old}'
            ) THEN
                ALTER TABLE {table} RENAME CONSTRAINT {old} TO {new};
            END IF;
        END $$
        """
    )


_NODE_TYPE_CONSTRAINT_NOTE = """
    ``NOT VALID`` is load-bearing, not laziness.

    This CHECK mirrors ``ManagedPipelineNodeType``, and the enum has legitimately
    shrunk over time: ``operation_propose``, ``operation_execute``,
    ``operation_report`` and ``analysis_output`` were retired from the code but
    never backfilled out of the table. A validating ADD CONSTRAINT therefore
    fails on any database that carries pipeline definitions from those features
    -- which is what took production's deploy loop down 52 times after this
    migration first shipped, while every environment without that history
    migrated cleanly.

    ``NOT VALID`` enforces the constraint on every future insert and update
    while grandfathering rows that predate the retirement, so the invariant
    holds going forward without this migration silently rewriting or deleting a
    customer's historical pipeline nodes. Deciding what those rows should become
    is a product question, not something a schema migration should answer.
    """


def _recreate_node_type_check(allowed: str) -> None:
    """Swap in the node-type CHECK without validating historical rows."""
    op.execute(
        "ALTER TABLE managed_pipeline_nodes "
        "ADD CONSTRAINT ck_managed_pipeline_node_type "
        f"CHECK (node_type IN ({allowed})) NOT VALID"
    )


def _rewrite_definition_snapshots(*, forward: bool) -> None:
    old_type, new_type = ("operation_run", "function_run") if forward else (
        "function_run",
        "operation_run",
    )
    old_key, new_key = ("operation_id", "function_id") if forward else (
        "function_id",
        "operation_id",
    )
    op.execute(
        f"""
        UPDATE managed_pipeline_definition_versions
        SET snapshot = jsonb_set(
            snapshot,
            '{{nodes}}',
            (
                SELECT jsonb_agg(
                    CASE
                        WHEN node->>'node_type' = '{old_type}' THEN
                            jsonb_set(
                                node,
                                '{{node_type}}',
                                to_jsonb('{new_type}'::text)
                            ) || jsonb_build_object(
                                'config',
                                CASE
                                    WHEN jsonb_typeof(node->'config') = 'object'
                                         AND (node->'config') ? '{old_key}'
                                    THEN ((node->'config') - '{old_key}'::text)
                                         || jsonb_build_object(
                                             '{new_key}', node->'config'->'{old_key}'
                                         )
                                    ELSE COALESCE(node->'config', '{{}}'::jsonb)
                                END
                            )
                        ELSE node
                    END
                    ORDER BY ordinal
                )
                FROM jsonb_array_elements(snapshot->'nodes')
                     WITH ORDINALITY AS entries(node, ordinal)
            )
        )
        WHERE jsonb_typeof(snapshot->'nodes') = 'array'
          AND EXISTS (
              SELECT 1
              FROM jsonb_array_elements(snapshot->'nodes') AS node
              WHERE node->>'node_type' = '{old_type}'
          )
        """
    )


def _rewrite_output_assets(*, forward: bool) -> None:
    old_type, new_type = ("operation_run", "function_run") if forward else (
        "function_run",
        "operation_run",
    )
    old_prefix, new_prefix = ("operation", "function") if forward else (
        "function",
        "operation",
    )
    old_role, new_role = ("operation_output", "function_output") if forward else (
        "function_output",
        "operation_output",
    )
    for table in ("managed_pipeline_run_nodes", "managed_pipeline_runs"):
        op.execute(
            f"""
            UPDATE {table}
            SET output_assets = (
                SELECT COALESCE(
                    jsonb_agg(
                        (asset
                            - '{old_prefix}_id'::text
                            - '{old_prefix}_name'::text
                            - '{old_prefix}_emitter'::text
                        )
                        || CASE WHEN asset ? '{old_prefix}_id'
                            THEN jsonb_build_object(
                                '{new_prefix}_id', asset->'{old_prefix}_id'
                            ) ELSE '{{}}'::jsonb END
                        || CASE WHEN asset ? '{old_prefix}_name'
                            THEN jsonb_build_object(
                                '{new_prefix}_name', asset->'{old_prefix}_name'
                            ) ELSE '{{}}'::jsonb END
                        || CASE WHEN asset ? '{old_prefix}_emitter'
                            THEN jsonb_build_object(
                                '{new_prefix}_emitter', asset->'{old_prefix}_emitter'
                            ) ELSE '{{}}'::jsonb END
                        || CASE WHEN asset->>'node_type' = '{old_type}'
                            THEN jsonb_build_object('node_type', '{new_type}')
                            ELSE '{{}}'::jsonb END
                        || CASE WHEN asset->>'role' = '{old_role}'
                            THEN jsonb_build_object('role', '{new_role}')
                            ELSE '{{}}'::jsonb END
                        ORDER BY ordinal
                    ),
                    '[]'::jsonb
                )
                FROM jsonb_array_elements(output_assets)
                     WITH ORDINALITY AS entries(asset, ordinal)
            )
            WHERE jsonb_typeof(output_assets) = 'array'
              AND EXISTS (
                  SELECT 1 FROM jsonb_array_elements(output_assets) AS asset
                  WHERE asset ? '{old_prefix}_id'
                     OR asset ? '{old_prefix}_name'
                     OR asset ? '{old_prefix}_emitter'
                     OR asset->>'node_type' = '{old_type}'
                     OR asset->>'role' = '{old_role}'
              )
            """
        )


def upgrade() -> None:
    op.rename_table("workflow_operations", "functions")
    op.rename_table("workflow_operation_run_manifests", "function_run_manifests")
    op.rename_table("workflow_package_access_requests", "function_package_access_requests")
    op.alter_column("function_run_manifests", "operation_id", new_column_name="function_id")

    for old, new in _FORWARD_INDEX_RENAMES:
        _rename_index(old, new)
    for table, old, new in _CONSTRAINT_RENAMES:
        _rename_constraint(table, old, new)

    op.drop_constraint("ck_managed_pipeline_node_type", "managed_pipeline_nodes", type_="check")
    op.execute(
        """
        UPDATE managed_pipeline_nodes
        SET node_type = 'function_run',
            config = CASE
                WHEN config ? 'operation_id'
                THEN (config - 'operation_id')
                     || jsonb_build_object('function_id', config->'operation_id')
                ELSE config
            END
        WHERE node_type = 'operation_run'
        """
    )
    op.execute(
        "UPDATE managed_pipeline_run_nodes SET node_type = 'function_run' "
        "WHERE node_type = 'operation_run'"
    )
    _rewrite_definition_snapshots(forward=True)
    _rewrite_output_assets(forward=True)
    _recreate_node_type_check(
        "'connector_sync','datatable_materialization','transform_run','function_run',"
        "'ontology_query','agent_run','stream_analytics','geocode','web_enrich',"
        "'quality_check','notification','external_webhook'"
    )

    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.execute(
        """
        UPDATE ontology_operation_type_definitions
        SET execution_adapter = 'function',
            adapter_config = CASE
                WHEN adapter_config ? 'workflow_operation_id'
                THEN (adapter_config - 'workflow_operation_id')
                     || jsonb_build_object(
                         'function_id', adapter_config->'workflow_operation_id'
                     )
                ELSE adapter_config
            END
        WHERE execution_adapter = 'workflow_operation'
        """
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email','function',"
        "'agent_task','media_comparison','resource_task','route_planning')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.execute(
        """
        UPDATE ontology_operation_type_definitions
        SET execution_adapter = 'workflow_operation',
            adapter_config = CASE
                WHEN adapter_config ? 'function_id'
                THEN (adapter_config - 'function_id')
                     || jsonb_build_object(
                         'workflow_operation_id', adapter_config->'function_id'
                     )
                ELSE adapter_config
            END
        WHERE execution_adapter = 'function'
        """
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email',"
        "'workflow_operation','agent_task','media_comparison','resource_task','route_planning')",
    )

    op.drop_constraint("ck_managed_pipeline_node_type", "managed_pipeline_nodes", type_="check")
    _rewrite_output_assets(forward=False)
    _rewrite_definition_snapshots(forward=False)
    op.execute(
        "UPDATE managed_pipeline_run_nodes SET node_type = 'operation_run' "
        "WHERE node_type = 'function_run'"
    )
    op.execute(
        """
        UPDATE managed_pipeline_nodes
        SET node_type = 'operation_run',
            config = CASE
                WHEN config ? 'function_id'
                THEN (config - 'function_id')
                     || jsonb_build_object('operation_id', config->'function_id')
                ELSE config
            END
        WHERE node_type = 'function_run'
        """
    )
    _recreate_node_type_check(
        "'connector_sync','datatable_materialization','transform_run','operation_run',"
        "'ontology_query','agent_run','stream_analytics','geocode','web_enrich',"
        "'quality_check','notification','external_webhook'"
    )

    for table, old, new in reversed(_CONSTRAINT_RENAMES):
        _rename_constraint(table, new, old)
    for old, new in reversed(_FORWARD_INDEX_RENAMES):
        _rename_index(new, old)

    op.alter_column("function_run_manifests", "function_id", new_column_name="operation_id")
    op.rename_table("function_package_access_requests", "workflow_package_access_requests")
    op.rename_table("function_run_manifests", "workflow_operation_run_manifests")
    op.rename_table("functions", "workflow_operations")
