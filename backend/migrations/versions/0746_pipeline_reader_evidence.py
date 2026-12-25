"""Complete actual reader footprints and verified transitive pipeline sources."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql

revision = "0746"
down_revision = "0745"
branch_labels = None
depends_on = None


def _scope(alias: str, kind: str, table: str) -> str:
    main = main_owned_sql(alias, table=table)
    branch = branch_owned_sql(alias, param="branch").replace(":branch", "p_branch")
    return (
        f"((p_branch IS NULL AND {main}) OR (p_branch IS NOT NULL AND "
        f"({branch} OR ({main} AND NOT EXISTS("
        "SELECT 1 FROM public.project_branch_changes c WHERE c.branch_id=p_branch "
        f"AND c.resource_kind='{kind}' AND c.logical_resource_id={alias}.id)))))"
    )


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    op.execute((folder / "0746_pipeline_reader_evidence.sql").read_text())
    source = (folder / "0746_pipeline_reader_sources.sql").read_text()
    for token, alias, kind, table in (
        ("ENTITY", "e", "entity", "entities"),
        ("RELATIONSHIP", "r", "relationship", "entity_relationships"),
        ("STATE", "s", "ontology_object_state", "ontology_object_states"),
        ("OPERATION", "o", "ontology_operation", "ontology_operation_runs"),
    ):
        source = source.replace(f"__{token}_SCOPE__", _scope(alias, kind, table))
    op.execute(source)
    op.execute((folder / "0746_pipeline_snapshot_read.sql").read_text())
    op.execute("""
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION lodge_pipeline_snapshot_source_evidence(uuid,jsonb),
                    lodge_require_pipeline_snapshot(uuid,uuid,uuid,uuid,text,text),
                    lodge_pipeline_staging_snapshot(uuid,uuid,uuid,text) TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    raise RuntimeError("Historical reader footprints cannot be discarded")
