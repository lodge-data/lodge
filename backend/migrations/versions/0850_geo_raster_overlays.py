"""Project-owned raster overlays for the geographic pane."""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0850_geo_raster_overlays"
down_revision = "0849_property_quote_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE geo_raster_overlays (
            id uuid PRIMARY KEY,
            tenant_id uuid,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            key varchar(64) NOT NULL,
            label varchar(120) NOT NULL,
            source_file_id uuid NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            entity_id uuid REFERENCES entities(id) ON DELETE CASCADE,
            west double precision NOT NULL,
            south double precision NOT NULL,
            east double precision NOT NULL,
            north double precision NOT NULL,
            opacity double precision NOT NULL,
            draw_order integer NOT NULL,
            legend jsonb,
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_geo_raster_overlay_project_key UNIQUE (project_id, key),
            CONSTRAINT ck_geo_raster_overlay_opacity CHECK (opacity >= 0 AND opacity <= 1),
            CONSTRAINT ck_geo_raster_overlay_draw_order
                CHECK (draw_order >= -1000 AND draw_order <= 1000),
            CONSTRAINT ck_geo_raster_overlay_bounds CHECK (
                west >= -180 AND east <= 180 AND west < east AND south >= -85.0511
                AND north <= 85.0511 AND south < north
            )
        );
        CREATE INDEX ix_geo_raster_overlays_tenant_id ON geo_raster_overlays(tenant_id);
        CREATE INDEX ix_geo_raster_overlays_project_id ON geo_raster_overlays(project_id);
        CREATE INDEX ix_geo_raster_overlays_source_file_id
            ON geo_raster_overlays(source_file_id);
        CREATE INDEX ix_geo_raster_overlays_entity_id ON geo_raster_overlays(entity_id);
    """)
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "geo_raster_overlays"
    )
    for statement in install_statements(table):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS geo_raster_overlays")
