"""Enforce access tuples on assets and inherit them into record content."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0680a"
down_revision = "0679a"
branch_labels = None
depends_on = None

# Frozen migration inventory. New asset kinds must install the same policy in
# their own migration; the registry contract checks coverage against the live DB.
_ASSETS = (
    "entities",
    "entity_relationships",
    "connector_configs",
    "data_tables",
    "model_assets",
    "documents",
    "web_corpora",
    "files",
    "videos",
    "tabular_ontology_mappings",
    "network_graph_projections",
    "network_mappings",
    "conversations",
    "ontology_operation_runs",
    "app_workspaces",
    "document_workspaces",
    "network_workspaces",
    "ontology_workspaces",
    "spreadsheet_workspaces",
    "transforms",
    "managed_pipeline_definitions",
    "published_datasets",
    "video_workspaces",
)
_PARENTS = {
    "entity_relationships": (("entities", "from_entity_id"), ("entities", "to_entity_id")),
    "entity_identifier_claims": (("entities", "entity_id"),),
    "ontology_property_values": (
        ("entities", "entity_id"),
        ("entity_relationships", "relationship_id"),
    ),
    "ontology_property_provenance": (
        ("entities", "entity_id"),
        ("entity_relationships", "relationship_id"),
    ),
    "entity_timeseries_observations": (("entities", "entity_id"),),
    "entity_timeseries_cache": (("entities", "entity_id"),),
    "entity_search_terms": (("entities", "entity_id"),),
    "entity_profiles": (("entities", "entity_id"),),
    "entity_geo_positions": (("entities", "entity_id"),),
    "entity_brief_snapshots": (("entities", "entity_id"),),
    "entity_embeddings": (("entities", "entity_id"),),
    "document_chunks": (("documents", "document_id"),),
    "document_elements": (("documents", "document_id"),),
    "network_workspace_entities": (
        ("network_workspaces", "workspace_id"),
        ("entities", "entity_id"),
    ),
    "network_graph_projection_nodes": (
        ("network_graph_projections", "projection_id"),
        ("entities", "entity_id"),
    ),
    "network_graph_projection_edges": (
        ("network_graph_projections", "projection_id"),
        ("entity_relationships", "relationship_id"),
    ),
}
_TABLES = tuple(dict.fromkeys((*_ASSETS, *_PARENTS)))
_VISIBLE = (
    "(SELECT public.lodge_has_access_principal()) AND ("
    "access_tuple_id IS NULL OR access_tuple_id = ANY (ARRAY("
    "SELECT tuple_id FROM public.principal_visible_tuples)))"
)


# Frozen tenant policy expressions: migration behavior cannot follow changes in
# the application's policy installer.
_CALLER_TENANT = "(SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)"
_NO_TENANT = "(SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '')"


def _tenant_visible(has_project_id: bool) -> str:
    own = f"{_NO_TENANT} OR tenant_id = {_CALLER_TENANT}"
    if has_project_id:
        return (
            f"({own} OR (tenant_id IS NULL AND project_id = ANY (ARRAY("
            f"SELECT owned.id FROM projects owned WHERE owned.tenant_id = {_CALLER_TENANT} "
            "OR owned.tenant_id IS NULL))))"
        )
    return f"({own})"


def upgrade() -> None:
    connection = op.get_bind()
    for table in _TABLES:
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN own_access_tuple_id uuid "
            "REFERENCES access_tuples(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED, "
            "ADD COLUMN access_tuple_id uuid REFERENCES access_tuples(id) "
            "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED"
        )
    source = Path(__file__).parents[1] / "sql" / "0680a_record_access.sql"
    op.execute(source.read_text())
    project_tables = set(
        connection.execute(
            text(
                "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND column_name = 'project_id'"
            )
        ).scalars()
    )
    for table in _TABLES:
        parents = _PARENTS.get(table, ())
        arguments = ", ".join(f"'{value}'" for pair in parents for value in pair)
        columns = ", ".join(
            dict.fromkeys(
                (
                    "own_access_tuple_id",
                    "access_tuple_id",
                    "tenant_id",
                    *(("project_id",) if table in project_tables else ()),
                    *(pair[1] for pair in parents),
                )
            )
        )
        op.execute(
            f"CREATE TRIGGER lodge_record_access BEFORE INSERT OR UPDATE OF {columns} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION lodge_record_access_guard({arguments})"
        )
    downstream: dict[str, list[tuple[str, str]]] = {}
    for child, parents in _PARENTS.items():
        for parent, column in parents:
            downstream.setdefault(parent, []).append((child, column))
    for parent, children in downstream.items():
        arguments = ", ".join(f"'{value}'" for pair in children for value in pair)
        op.execute(
            "CREATE TRIGGER lodge_propagate_record_access "
            f"AFTER UPDATE ON {parent} "
            "FOR EACH ROW WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id) "
            f"EXECUTE FUNCTION lodge_propagate_record_access({arguments})"
        )


def install_policies(operations) -> None:
    project_tables = set(
        operations.get_bind()
        .execute(
            text(
                "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND column_name = 'project_id'"
            )
        )
        .scalars()
    )
    for table in _TABLES:
        tenant = _tenant_visible(table in project_tables)
        operations.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        operations.execute(
            f"CREATE POLICY lodge_record_access ON {table} AS RESTRICTIVE FOR ALL "
            f"USING ({tenant} AND ({_VISIBLE})) WITH CHECK ({tenant} AND ({_VISIBLE}))"
        )


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS lodge_propagate_record_access ON {table}")
        op.execute(f"DROP TRIGGER lodge_record_access ON {table}")
        op.execute(
            f"ALTER TABLE {table} DROP COLUMN access_tuple_id, DROP COLUMN own_access_tuple_id"
        )
    op.execute("DROP FUNCTION lodge_propagate_record_access()")
    op.execute("DROP FUNCTION lodge_record_access_guard()")
    op.execute("DROP FUNCTION lodge_combine_access_tuples(uuid, uuid[])")
