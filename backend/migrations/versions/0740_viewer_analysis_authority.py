"""Bind background viewer analytics to signed, revocable private authority."""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0740"
down_revision = "0739"
branch_labels = None
depends_on = None

# Every topology and admission input versions the private receipt independently
# of the runtime-writable shared response-cache journal.
_INPUTS = {
    "public.entities": "project",
    "public.entity_relationships": "project",
    "public.ontology_property_values": "project",
    "public.ontology_property_definitions": "project",
    "public.entity_type_definitions": "project",
    "public.entity_graph_revisions": "project",
    "public.entity_graph_revision_memberships": "project",
    "public.entity_graph_effective_memberships": "revision",
    "public.entity_graph_effective_membership_completions": "revision",
    "public.project_branches": "project",
    "public.project_branch_changes": "project",
    "public.project_main_members": "project",
    "public.tabular_relationship_bundles": "project",
    "public.tabular_ontology_mappings": "project",
    "public.entity_tabular_contributions": "project",
    "public.ontology_projection_runs": "project",
    "public.access_rules": "project",
    "public.access_tuples": "project",
    "public.access_dimensions": "project",
    "public.access_keys": "project",
    "public.access_principal_grants": "project",
    "public.principal_visible_tuples": "project",
    "public.access_principal_links": "project",
    "public.access_requirement_contributions": "project",
    "public.entity_restricted_properties": "project",
    "public.access_column_requirements": "project",
    "lodge_private.access_record_holds": "project",
    "lodge_private.property_rule_contributions": "project",
    "lodge_private.operation_rule_contributions": "project",
    "lodge_private.bundled_relationship_access": "project",
    "lodge_private.asset_access_instances": "project",
    "public.network_graph_projection_nodes": "projection",
    "public.network_graph_projection_edges": "projection",
    "public.tabular_relationship_assertions": "contribution",
    "public.project_members": "project",
    "public.project_group_members": "project",
    "public.role_definitions": "tenant",
    "public.tenant_role_grants": "tenant",
    "public.group_members": "tenant",
    "public.groups": "tenant",
    "public.users": "tenant",
    "public.service_accounts": "tenant",
    "public.guests": "tenant",
    "public.projects": "self",
    "public.tenants": "tenant",
    "public.asset_embed_tokens": "tenant",
    "public.published_datasets": "project",
    "public.network_workspaces": "project",
    "public.public_app_publications": "project",
    "public.public_app_access_policies": "project",
}


def _foreign_key_steps() -> list[str]:
    steps = []
    for column, parent in (
        ("request_id", "network_graph_artifact_requests"),
        ("project_id", "projects"),
        ("projection_id", "network_graph_projections"),
    ):
        constraint = f"network_analysis_receipts_{column}_fkey"
        definition = f"FOREIGN KEY ({column}) REFERENCES {parent}(id) ON DELETE CASCADE"
        steps.append(f"""
            DO $foreign_key$ DECLARE existing text; BEGIN
                SELECT pg_get_constraintdef(oid) INTO existing FROM pg_constraint
                WHERE conrelid='lodge_private.network_analysis_receipts'::regclass
                    AND conname='{constraint}';
                IF existing IS NULL THEN
                    ALTER TABLE lodge_private.network_analysis_receipts
                        ADD CONSTRAINT {constraint} {definition};
                ELSIF existing <> '{definition}' THEN
                    RAISE EXCEPTION 'Unexpected analytics foreign key: {constraint}';
                END IF;
            END $foreign_key$;
        """)
    return steps


def _trigger_steps() -> list[str]:
    steps = []
    for table, mode in _INPUTS.items():
        for action in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            references = []
            if action in {"UPDATE", "DELETE"}:
                references.append("OLD TABLE AS analysis_old")
            if action in {"INSERT", "UPDATE"}:
                references.append("NEW TABLE AS analysis_new")
            transition = f"REFERENCING {' '.join(references)}" if references else ""
            steps.append(
                f"CREATE OR REPLACE TRIGGER lodge_network_analysis_{action.lower()} "
                f"AFTER {action} ON {table} "
                f"{transition} FOR EACH STATEMENT "
                f"EXECUTE FUNCTION lodge_private.network_analysis_changed('{mode}')"
            )
    return steps


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    # Private preparation takes no write-conflicting lock on live source tables.
    # Reentry preserves already-issued receipts and completed result populations.
    for name in ("state", "commands", "invalidation"):
        op.execute((folder / f"0740_network_analysis_{name}.sql").read_text())
    # Entering the autocommit block commits preparation. Each FK or trigger then
    # releases its live-table lock before another source can make it wait.
    execute_with_lock_retries(op, [*_foreign_key_steps(), *_trigger_steps()])
    op.execute("""
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION lodge_network_analysis_identity(uuid,text,boolean)
                    TO lodge_app;
                GRANT EXECUTE ON FUNCTION lodge_network_analysis_command(text,text,text)
                    TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    raise RuntimeError("Viewer analysis receipts must retain their original authority")
