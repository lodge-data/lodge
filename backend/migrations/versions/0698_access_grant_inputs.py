"""Require current authority for grant-driving content, including worker writes."""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0698"
down_revision = "0697"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0698_access_grant_inputs.sql").read_text())
    op.execute((Path(__file__).parents[1] / "sql" / "0698_access_input_evidence.sql").read_text())
    op.execute((Path(__file__).parents[1] / "sql" / "0698_access_input_authority.sql").read_text())
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0698_access_resolution_reviews.sql").read_text()
    )
    for table in tenant_tables(op.get_bind()):
        if table.name != "access_input_approvals":
            continue
        for statement in install_statements(table):
            op.execute(statement)
        op.execute(
            "CREATE POLICY lodge_access_input_read ON "
            "access_input_approvals AS RESTRICTIVE FOR SELECT USING "
            "(lodge_access_admin_write_allowed(project_id,'read',"
            "project_id::text))"
        )
        for operation in ("INSERT", "UPDATE", "DELETE"):
            clause = "WITH CHECK" if operation == "INSERT" else "USING"
            extra = " WITH CHECK (false)" if operation == "UPDATE" else ""
            op.execute(
                f"CREATE POLICY lodge_access_input_no_{operation.lower()} "
                f"ON access_input_approvals AS RESTRICTIVE FOR {operation} "
                f"{clause} (false){extra}"
            )
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    for kind, table in (
        *[(kind, table) for kind, table in assets.items() if kind != "model_studio"],
        ("asset_edge", "asset_edges"),
        ("property_value", "entity_restricted_properties"),
    ):
        for operation in ("INSERT", "UPDATE", "DELETE"):
            refs = []
            if operation != "INSERT":
                refs.append("OLD TABLE AS lodge_old_inputs")
            if operation != "DELETE":
                refs.append("NEW TABLE AS lodge_new_inputs")
            op.execute(
                f"CREATE TRIGGER lodge_grant_inputs_{operation.lower()} "
                f"AFTER {operation} ON {table} "
                f"REFERENCING {' '.join(refs)} FOR EACH STATEMENT "
                f"EXECUTE FUNCTION lodge_private.guard_grant_input_statement('{kind}')"
            )


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_input_approvals)")):
        raise RuntimeError("input approval history must be retained")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_rules WHERE enabled)")):
        raise RuntimeError(
            "grant input protection cannot be removed from an active governed database"
        )
    if op.get_bind().scalar(
        text("SELECT EXISTS(SELECT 1 FROM lodge_private.resolution_input_reviews)")
    ):
        raise RuntimeError("resolution input review history must be retained")
    op.execute("DROP FUNCTION lodge_resolution_input_reviews(uuid,uuid,integer,integer)")
    op.execute("DROP FUNCTION lodge_revoke_resolution_input_review(uuid,uuid,uuid)")
    op.execute("DROP FUNCTION lodge_approve_resolution_input_review(uuid,uuid,uuid,text)")
    op.execute("DROP FUNCTION lodge_request_resolution_input_review(uuid,uuid,integer,uuid)")
    op.execute("DROP FUNCTION lodge_request_resolution_claim_review(uuid,uuid,integer,uuid)")
    op.execute("DROP FUNCTION lodge_private.resolution_claim_snapshot(uuid)")
    op.execute("DROP FUNCTION lodge_private.resolution_revision_snapshot(uuid)")
    op.execute(
        "DROP TABLE "
        "lodge_private.resolution_review_changes,lodge_private.resolution_review_inputs,"
        "lodge_private.resolution_review_pairs,lodge_private.resolution_input_reviews"
    )
    op.execute("DROP FUNCTION lodge_access_input_purposes(uuid,text)")
    op.execute("DROP FUNCTION lodge_publish_access_input_policy(text,text)")
    op.execute("DROP TABLE lodge_private.access_input_policies")
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    for kind, table in (
        *[(kind, table) for kind, table in assets.items() if kind != "model_studio"],
        ("asset_edge", "asset_edges"),
        ("property_value", "entity_restricted_properties"),
    ):
        for operation in ("insert", "update", "delete"):
            op.execute(f"DROP TRIGGER lodge_grant_inputs_{operation} ON {table}")
    for table, trigger in (
        ("access_key_authorities", "lodge_access_input_authority_change"),
        ("access_input_approvals", "lodge_access_input_approval_change"),
        ("users", "lodge_access_input_actor_change"),
        ("role_definitions", "lodge_access_input_role_change"),
        ("tabular_ontology_mappings", "lodge_access_input_mapping_change"),
        ("projects", "lodge_access_project_authority_change"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    op.execute("DROP FUNCTION lodge_private.on_project_authority_change()")
    op.execute(
        "DROP FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid)"
    )
    op.execute("DROP FUNCTION lodge_revoke_access_input_approval(uuid,uuid,uuid)")
    op.execute("DROP FUNCTION lodge_private.grant_input_write_allowed(uuid,text,jsonb,text,uuid)")
    op.execute("DROP FUNCTION lodge_private.grant_input_source_approval(uuid,uuid,text,jsonb)")
    op.execute("DROP FUNCTION lodge_private.attest_guarded_access_inputs(uuid,integer,text,jsonb)")
    op.execute("DROP FUNCTION lodge_private.attest_access_inputs(uuid,text,jsonb)")
    op.execute("DROP FUNCTION lodge_private.access_input_digest(jsonb,text,jsonb)")
    op.execute("DROP FUNCTION lodge_private.access_input_projection(jsonb,text,jsonb)")
    op.execute(
        "DROP TABLE lodge_private.access_work_diagnostics,"
        "lodge_private.access_input_evidence,access_input_approvals"
    )
    op.execute("DROP FUNCTION lodge_private.guard_input_approval_identity()")
    op.execute("DROP FUNCTION lodge_private.guard_grant_input_statement()")
    op.execute("DROP FUNCTION lodge_private.property_input_projection(jsonb,jsonb,text,jsonb)")
    op.execute("DROP FUNCTION lodge_private.grant_input_write_allowed(uuid,text,jsonb,text)")
    op.execute("DROP FUNCTION lodge_private.grant_input_semantic(text,jsonb)")
    op.execute("DROP FUNCTION lodge_private.grant_asset_project(text,uuid)")
