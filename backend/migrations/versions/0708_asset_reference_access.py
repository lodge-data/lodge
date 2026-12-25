"""Keep references and pipeline children inside their current asset boundary."""

from pathlib import Path

from alembic import op

revision = "0708"
down_revision = "0707"
branch_labels = None
depends_on = None

# Frozen registry inventory. The contract checks future registry additions.
_ASSETS = (
    ("entity", "entities"),
    ("relationship", "entity_relationships"),
    ("connector", "connector_configs"),
    ("datatable", "data_tables"),
    ("model", "model_assets"),
    ("document", "documents"),
    ("web_corpus", "web_corpora"),
    ("file", "files"),
    ("video", "videos"),
    ("tabular_ontology_mapping", "tabular_ontology_mappings"),
    ("network_graph_projection", "network_graph_projections"),
    ("network_mapping", "network_mappings"),
    ("conversation", "conversations"),
    ("ontology_operation", "ontology_operation_runs"),
    ("document_workspace", "document_workspaces"),
    ("video_workspace", "video_workspaces"),
    ("network_workspace", "network_workspaces"),
    ("spreadsheet_workspace", "spreadsheet_workspaces"),
    ("ontology_workspace", "ontology_workspaces"),
    ("app_workspace", "app_workspaces"),
    ("published_dataset", "published_datasets"),
    ("transform", "transforms"),
    ("workflow_automation", "managed_pipeline_definitions"),
)


def upgrade() -> None:
    sources = [
        f"SELECT '{kind}'::text AS kind,id,project_id FROM public.{table}"
        for kind, table in _ASSETS
    ]
    sources.append(
        "SELECT 'model_studio'::text AS kind,id,id AS project_id FROM public.projects "
        "WHERE (SELECT public.lodge_has_access_principal())"
    )
    op.execute(
        "CREATE VIEW public.lodge_visible_asset_references WITH (security_invoker=true) AS "
        + " UNION ALL ".join(sources)
    )
    source = Path(__file__).parents[1] / "sql" / "0708_asset_reference_access.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    raise RuntimeError(
        "Current asset admission must remain active while rolling the application back"
    )
