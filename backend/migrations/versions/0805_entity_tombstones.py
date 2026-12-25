"""Record why an entity row ended, so an issued id never answers with nothing.

``entity_tombstones`` holds one row per entity id whose row was hard-deleted:
the reason, the successor when one took over, and the actor. Every writer that
deletes an ``entities`` row writes the tombstone in the same transaction
(``backend.modules.ontology.entity_tombstones``), and
``backend.modules.ontology.entity_refs`` resolves an id to the entity, its
survivor or its tombstone.

The table is policed by tenant row security like every tenant table, plus a
restrictive read policy on ``access_tuple_id``, the record requirement the
entity carried when it was deleted. ``owning_branch_id`` is the branch that
owned the row (NULL for Main), and a branch's tombstone is served only while
that branch is selected.
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0805"
down_revision = "0804"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        """
        CREATE TABLE entity_tombstones (
            tenant_id UUID,
            entity_id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
            reason VARCHAR(64) NOT NULL,
            successor_id UUID,
            actor_id UUID REFERENCES users (id) ON DELETE SET NULL,
            access_tuple_id UUID,
            owning_branch_id UUID,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_entity_tombstones_tenant_id ON entity_tombstones (tenant_id)")
    op.execute("CREATE INDEX ix_entity_tombstones_project ON entity_tombstones (project_id)")
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "entity_tombstones"
    )
    for statement in install_statements(table):
        op.execute(statement)
    # A tombstone is readable by whoever could have read the entity: the record
    # requirement the entity carried when it was deleted, snapshotted in
    # access_tuple_id, is tested the way the entity policy tests it.
    op.execute(
        "CREATE POLICY lodge_record_access ON entity_tombstones AS RESTRICTIVE FOR SELECT "
        "USING ((SELECT public.lodge_has_access_principal()) AND ("
        "access_tuple_id IS NULL OR access_tuple_id = ANY (ARRAY("
        "SELECT tuple_id FROM public.principal_visible_tuples))))"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("DROP TABLE entity_tombstones")
