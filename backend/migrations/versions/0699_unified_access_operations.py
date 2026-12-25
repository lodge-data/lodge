"""Retain operation-specific requirements within the canonical access model."""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.project_branches.contract import LAYERED_TABLES, UNBRANCHED_PLANE_TABLES

revision = "0699"
down_revision = "0698"
branch_labels = None
depends_on = None

_APPROVAL_INPUTS = (
    "access_input_approvals",
    "access_key_authorities",
    "users",
    "group_members",
    "project_members",
    "project_group_members",
    "tenant_role_grants",
    "role_definitions",
    "tabular_ontology_mappings",
    "asset_materializations",
)
_HISTORY_INPUTS = (
    ("asset_versions", "asset", "asset_kind,asset_id"),
    ("collab_documents", "asset", "asset_kind,asset_id"),
    ("workspace_snapshots", "workspace", "workspace_kind,workspace_id"),
    ("datatable_schema_snapshots", "datatable", "datatable_id"),
    ("ontology_operation_input_snapshots", "ontology_operation", "operation_run_id"),
)
_INHERITED_CONTENT = (
    ("document_workspace_attachments", "document_workspaces", "workspace_id", True),
    ("managed_pipeline_nodes", "managed_pipeline_definitions", "definition_id", True),
    ("managed_pipeline_triggers", "managed_pipeline_definitions", "definition_id", True),
    ("messages", "conversations", "conversation_id", False),
)
_SEARCH_WRITERS = (
    "lodge_insert_entity_search_terms_bulk",
    "lodge_refresh_entity_search_terms_bulk_update",
)


def _input_projection(*, contexts: bool) -> str:
    evidence = (Path(__file__).parents[1] / "sql" / "0698_access_input_evidence.sql").read_text()
    projection = (
        "CREATE FUNCTION lodge_private.access_input_projection"
        + evidence.split("CREATE FUNCTION lodge_private.access_input_projection", 1)[1].split(
            "CREATE FUNCTION lodge_private.access_input_digest", 1
        )[0]
    ).replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    return (
        projection.replace("identifier_input_facts", "identifier_input_contexts")
        if contexts
        else projection
    )


def upgrade() -> None:
    # A new protected row may be unreadable until review. Its synchronous index
    # writer still needs to inherit that row's access metadata in this transaction.
    for function in _SEARCH_WRITERS:
        op.execute(f"ALTER FUNCTION public.{function}() SET SCHEMA lodge_private")
        op.execute(f"ALTER FUNCTION lodge_private.{function}() SECURITY DEFINER")
        op.execute(
            f"ALTER FUNCTION lodge_private.{function}() SET search_path=pg_catalog,public,pg_temp"
        )
        op.execute(f"REVOKE ALL ON FUNCTION lodge_private.{function}() FROM PUBLIC")
        op.execute(
            "DO $revoke$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN "
            f"REVOKE ALL ON FUNCTION lodge_private.{function}() FROM lodge_app; "
            "END IF; END $revoke$"
        )
    for child, parent, column, project_scoped in _INHERITED_CONTENT:
        same_project = f" AND parent.project_id={child}.project_id" if project_scoped else ""
        visible = (
            f"(SELECT true FROM {parent} parent WHERE "
            f"parent.id={child}.{column}{same_project}) IS TRUE"
        )
        op.execute(f"ALTER TABLE {child} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY lodge_parent_record_access ON {child} AS RESTRICTIVE FOR ALL "
            f"USING ({visible}) WITH CHECK ({visible})"
        )
    normalization = Path(__file__).parents[1] / "sql" / "0699_access_key_normalization.sql"
    op.execute(normalization.read_text())
    source = Path(__file__).parents[1] / "sql" / "0699_access_operations.sql"
    op.execute(source.read_text())
    instances = Path(__file__).parents[1] / "sql" / "0699_classification_instances.sql"
    op.execute(instances.read_text())
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    for kind, table in assets.items():
        op.execute(
            f"CREATE TRIGGER lodge_classification_instance_deleted AFTER DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION "
            f"lodge_private.enqueue_deleted_classification_instance('{kind}')"
        )
    contexts = Path(__file__).parents[1] / "sql" / "0699_access_evaluation_contexts.sql"
    context_sql = contexts.read_text()
    branch_column = "(to_jsonb(r)->>'project_branch_id')::uuid"
    for marker, value in (
        (
            "%LAYERED_TABLES%",
            "ARRAY[" + ",".join(repr(name) for name in sorted(LAYERED_TABLES)) + "]::text[]",
        ),
        (
            "%UNBRANCHED_TABLES%",
            "ARRAY["
            + ",".join(repr(name) for name in sorted(UNBRANCHED_PLANE_TABLES))
            + "]::text[]",
        ),
        (
            "%MAIN_LAYERED%",
            "'"
            + main_owned_sql(None, table="entities", column=branch_column).replace("'", "''")
            + "'",
        ),
        (
            "%MAIN_UNLAYERED%",
            "'" + main_owned_sql(None, column=branch_column).replace("'", "''") + "'",
        ),
    ):
        context_sql = context_sql.replace(marker, value)
    op.execute(context_sql)
    identifiers = Path(__file__).parents[1] / "sql" / "0699_access_identifier_inputs.sql"
    identifier_sql = identifiers.read_text()
    for marker, predicate in (
        ("%MAIN_ENTITY%", main_owned_sql("e", table="entities")),
        ("%MAIN_CLAIM%", main_owned_sql("c", table="entity_identifier_claims")),
        (
            "%MAIN_INPUT%",
            main_owned_sql(
                None, table="entity_identifier_claims", column="(input->>'project_branch_id')::uuid"
            ),
        ),
    ):
        identifier_sql = identifier_sql.replace(marker, predicate)
    op.execute(identifier_sql)
    op.execute(_input_projection(contexts=True))
    branch_inputs = Path(__file__).parents[1] / "sql" / "0699_access_branch_inputs.sql"
    op.execute(branch_inputs.read_text())
    revocation = Path(__file__).parents[1] / "sql" / "0699_access_input_revocation.sql"
    op.execute(revocation.read_text())
    for table in _APPROVAL_INPUTS:
        event = (
            "UPDATE OF is_active,is_admin,tenant_id OR DELETE"
            if table == "users"
            else "UPDATE OR DELETE"
        )
        op.execute(
            f"CREATE TRIGGER lodge_classification_approval_changed AFTER {event} ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION lodge_private.invalidate_classification_approvals()"
        )
    history = Path(__file__).parents[1] / "sql" / "0699_access_history_operations.sql"
    op.execute(history.read_text())
    for table, mode, columns in _HISTORY_INPUTS:
        op.execute(
            f"CREATE TRIGGER lodge_history_operation_capture AFTER INSERT OR UPDATE OF {columns} "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION "
            f"lodge_private.capture_history_operations('{mode}')"
        )
    op.execute(
        "SELECT lodge_private.retain_history_operations(project_id,asset_kind,asset_id) "
        "FROM lodge_private.history_access_sources WHERE project_id IS NOT NULL"
    )
    transfer = Path(__file__).parents[1] / "sql" / "0699_access_transfer_evidence.sql"
    op.execute(transfer.read_text())
    column_keys = Path(__file__).parents[1] / "sql" / "0699_table_column_key_reviews.sql"
    op.execute(column_keys.read_text())
    op.execute(
        "UPDATE access_rules SET applied_version=0 WHERE enabled AND kind='classification' "
        "AND coalesce(definition->>'target','record')='record'"
    )
    op.execute(
        "INSERT INTO access_work(tenant_id,project_id,kind,rule_id,payload) "
        "SELECT r.tenant_id,r.project_id,'rule_apply',r.id,"
        '\'{"rule_kind":"classification"}\'::jsonb '
        "FROM access_rules r WHERE r.enabled AND r.kind='classification' "
        "AND coalesce(r.definition->>'target','record')='record' AND NOT EXISTS("
        "SELECT 1 FROM access_work w WHERE w.rule_id=r.id AND w.kind='rule_apply' "
        "AND w.status IN ('queued','running','cancelling'))"
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM lodge_private.operation_rule_contributions) "
            "OR EXISTS(SELECT 1 FROM access_dimensions WHERE case_sensitive) "
            "OR EXISTS(SELECT 1 FROM access_rules) OR EXISTS(SELECT 1 FROM access_tuples) "
            "OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds) "
            "OR EXISTS(SELECT 1 FROM lodge_private.history_operation_requirements)"
            " OR EXISTS(SELECT 1 FROM lodge_private.classification_instance_effects)"
            " OR EXISTS(SELECT 1 FROM lodge_private.table_column_key_reviews)"
        )
    ):
        raise RuntimeError("cannot remove operation-specific restrictions while in use")
    for table in ("asset_versions", "collab_documents", "datatable_schema_snapshots"):
        op.execute(f"DROP POLICY lodge_table_column_key_review ON {table}")
    op.execute("DROP FUNCTION lodge_private.assert_table_column_keys_ready()")
    op.execute(
        "DROP FUNCTION lodge_private.record_table_column_key_review"
        "(uuid,uuid,jsonb,jsonb,jsonb,text)"
    )
    op.execute("DROP FUNCTION lodge_private.table_column_key_evidence(uuid,uuid)")
    op.execute("DROP TABLE lodge_private.table_column_key_reviews")
    op.execute(
        "ALTER TABLE lodge_private.property_rule_contributions DROP COLUMN original_property_names"
    )
    op.execute("DROP FUNCTION lodge_private.merge_column_originals(jsonb)")
    for function in _SEARCH_WRITERS:
        op.execute(f"ALTER FUNCTION lodge_private.{function}() SET SCHEMA public")
        op.execute(f"ALTER FUNCTION public.{function}() SECURITY INVOKER")
        op.execute(f"ALTER FUNCTION public.{function}() RESET search_path")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{function}() TO PUBLIC")
    for child, _, _, _ in _INHERITED_CONTENT:
        op.execute(f"DROP POLICY lodge_parent_record_access ON {child}")
    op.execute("DROP FUNCTION lodge_admitted_document_payload_evidence(uuid,uuid,text)")
    op.execute("DROP FUNCTION lodge_admitted_tuple_evidence(uuid,text,uuid,text,text[])")
    op.execute("DROP FUNCTION lodge_private.transfer_principal_current(uuid)")
    op.execute("DROP FUNCTION lodge_private.copy_read_floor(uuid,text,uuid,uuid)")
    op.execute("DROP TRIGGER lodge_access_branch_input_changed ON project_branch_changes")
    op.execute("DROP FUNCTION lodge_private.guard_branch_access_input()")
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    for table in assets.values():
        op.execute(f"DROP TRIGGER lodge_classification_instance_deleted ON {table}")
    op.execute("DROP FUNCTION lodge_private.enqueue_deleted_classification_instance()")
    op.execute("DROP FUNCTION lodge_private.project_classification_instances(uuid,text,uuid,uuid)")
    op.execute("DROP TABLE lodge_private.classification_instance_effects")
    for table, _, _ in _HISTORY_INPUTS:
        op.execute(f"DROP TRIGGER lodge_history_operation_capture ON {table}")
    op.execute("DROP FUNCTION lodge_history_operation_denied(uuid,text,uuid,text)")
    op.execute("DROP FUNCTION lodge_inherit_history_access(text,uuid,uuid)")
    op.execute(
        "ALTER FUNCTION lodge_private.lodge_inherit_history_read_access(text,uuid,uuid) "
        "SET SCHEMA public"
    )
    op.execute(
        "ALTER FUNCTION public.lodge_inherit_history_read_access(text,uuid,uuid) "
        "RENAME TO lodge_inherit_history_access"
    )
    op.execute(
        "DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN "
        "GRANT EXECUTE ON FUNCTION lodge_inherit_history_access(text,uuid,uuid) TO lodge_app; "
        "END IF; END $grant$"
    )
    op.execute(
        "DROP TRIGGER lodge_history_operation_changed ON lodge_private.operation_rule_contributions"
    )
    op.execute("DROP FUNCTION lodge_private.propagate_history_operations()")
    op.execute("DROP FUNCTION lodge_private.capture_history_operations()")
    op.execute("DROP FUNCTION lodge_private.retain_history_operations(uuid,text,uuid,text,uuid)")
    op.execute("DROP TABLE lodge_private.history_operation_requirements")
    for table in _APPROVAL_INPUTS:
        op.execute(f"DROP TRIGGER lodge_classification_approval_changed ON {table}")
    op.execute("DROP FUNCTION lodge_private.invalidate_classification_approvals()")
    op.execute("DROP FUNCTION lodge_denied_access_operations(uuid,text,uuid[],text)")
    op.execute("DROP FUNCTION lodge_private.copy_access_operations(uuid,text,uuid,uuid)")
    op.execute("DROP FUNCTION lodge_private.hold_rule_access_record(uuid,text,uuid,uuid)")
    for action in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER lodge_access_identifier_{action} ON entity_identifier_claims")
    op.execute("DROP FUNCTION lodge_private.guard_identifier_input_statement()")
    op.execute("DROP FUNCTION lodge_private.identifier_input_facts(uuid,uuid,jsonb)")
    op.execute("DROP FUNCTION lodge_private.identifier_input_contexts(uuid,uuid,jsonb)")
    op.execute(_input_projection(contexts=False))
    op.execute(
        "DROP FUNCTION lodge_private.access_identifier_values"
        "(uuid,uuid[],uuid[],jsonb,uuid,boolean)"
    )
    op.execute("DROP FUNCTION lodge_private.access_evaluation_contexts(uuid,text,uuid)")
    # Restore the exact preceding read/hold definitions before removing the column.
    source = (Path(__file__).parents[1] / "sql" / "0692_access_change_triggers.sql").read_text()
    hold = source.split("CREATE FUNCTION lodge_private.hold_access_record", 1)[1].split(
        "CREATE FUNCTION lodge_private.rules_watch", 1
    )[0]
    op.execute("CREATE OR REPLACE FUNCTION lodge_private.hold_access_record" + hold)
    barriers = (Path(__file__).parents[1] / "sql" / "0693_access_refresh_barriers.sql").read_text()
    for start, end in (
        ("CREATE FUNCTION lodge_pending_access_projects", "REVOKE ALL ON FUNCTION lodge_pending"),
        ("CREATE FUNCTION lodge_access_held_targets", "CREATE FUNCTION lodge_access_held_ids"),
    ):
        statement = start + barriers.split(start, 1)[1].split(end, 1)[0]
        op.execute(statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute("ALTER TABLE lodge_private.access_record_holds DROP COLUMN operations")
    op.execute("DROP INDEX lodge_private.ix_access_record_holds_rule")
    op.execute(
        "ALTER TABLE lodge_private.access_record_holds DROP CONSTRAINT access_record_holds_pkey"
    )
    op.execute("ALTER TABLE lodge_private.access_record_holds DROP COLUMN rule_id")
    op.execute("ALTER TABLE lodge_private.access_record_holds DROP COLUMN instance_id")
    op.execute(
        "ALTER TABLE lodge_private.access_record_holds "
        "ADD PRIMARY KEY(project_id,target_kind,target_id)"
    )
    op.execute("DROP TABLE lodge_private.operation_rule_contributions")
    op.execute("DROP TRIGGER lodge_dimension_case_immutable ON access_dimensions")
    op.execute("DROP FUNCTION lodge_private.guard_dimension_case()")
    op.execute("ALTER TABLE access_dimensions DROP COLUMN case_sensitive")
