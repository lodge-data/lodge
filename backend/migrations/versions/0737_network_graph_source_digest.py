"""Opaque network source freshness independent of a viewer's row visibility."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import main_owned_sql, same_scope_sql

revision = "0737"
down_revision = "0736"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = (
        Path(__file__).parents[1] / "sql" / "0737_network_graph_source_digest.sql"
    ).read_text()
    sources = (
        "entities",
        "entity_relationships",
        "tabular_relationship_bundles",
        "entity_tabular_contributions",
        "ontology_entity_contributions",
        "entity_document_contributions",
        "ontology_relationship_contributions",
        "ontology_schemas",
        "entity_identifier_claims",
        "entity_resolution_contracts",
        "entity_resolution_decisions",
        "entity_type_definitions",
        "ontology_projection_runs",
        "entity_geo_positions",
    )
    main = (
        "CASE source_name "
        + " ".join(
            "WHEN '"
            + table
            + "' THEN '"
            + main_owned_sql(None, table=table).replace("'", "''")
            + "'"
            for table in sources
        )
        + " ELSE 'branch_id IS NULL' END"
    )
    source = source.replace("__MAIN_PREDICATES__", main)
    source = source.replace(
        "__COMPACT_MAIN__", main_owned_sql("source_row", table="entity_tabular_contributions")
    )
    source = source.replace(
        "__COMPACT_SAME_SCOPE__",
        same_scope_sql(
            "source_row.project_branch_id",
            "compact.project_branch_id",
            left_table="entity_tabular_contributions",
            right_table="tabular_relationship_assertions",
        ),
    )
    op.execute(source)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_network_graph_source_digest(uuid,uuid,text)")
