"""Let a relationship in one project point at an entity of another project.

Stage 3 of the shared ontology. Every column is additive and nullable, and NULL
keeps today's meaning (the same project), so no existing row changes.

* ``relationship_type_definitions.from_type_project_id`` and ``to_type_project_id``
  name the project that owns the entity type on each side of a relationship
  type. The entity type is still referenced by name inside that project. A
  trigger refuses a project of another tenant and locks the named projects so a
  concurrent deletion or tenant move sees the declaration.
* ``entity_relationships.from_entity_project_id`` and ``to_entity_project_id``
  hold the owning project of an endpoint that is not the edge's own project.
  A trigger stamps them from the endpoint entities with one definer probe of both
  endpoints, so a writer cannot leave them out. A same-project edge takes no lock;
  a cross-project edge locks its projects and endpoints in id order and records
  its project in ``lodge_private.cross_project_link_projects``.
* ``lodge_relationship_endpoint_read`` (rule 7) is a restrictive policy: an edge
  that reaches another project is visible only to a caller who can read that
  project and see the endpoint entity there. A same-project edge stops at its
  first arm.
* ``network_graph_projection_edges`` carries the same two endpoint stamps, copied by
  ``lodge_projection_edge_access_guard`` from the relationship row it already reads;
  its trigger also fires on the stamp columns, so an update cannot clear them.
  ``network_graph_projection_nodes.entity_project_id`` names the owning project of a
  node of another project, stamped by a definer trigger from the entity and the
  projection. Both get a restrictive read policy of the same form.
* Child records of a relationship (contributions, property values and provenance,
  proposals, run observations, restricted properties) follow their relationship. A
  child row of a project that never wrote a cross-project edge is decided by one
  comparison against the short list of linking projects. A row of a linking project
  calls ``lodge_relationship_child_known``, a definer that decides from primary-key
  lookups and the caller's per-statement entity-read inputs, and falls back to
  ``lodge_relationship_child_visible`` under row security when it cannot decide. The
  planner cannot inline either, so other projects never plan or run their probes. A
  child row that names an entity of another project lists its project, by a definer
  trigger, before anyone can read it.
  Tabular relationship assertions keep row security off, as before.
* Two covering indexes of relationship contributions are rebuilt with the endpoint
  columns the child policy reads, so project-scale audits stay index-only.
* Partial indexes, built concurrently, answer the questions the stage asks from
  entries that exist only for cross-project rows.
* The tenant portability export names the four new relationship and relationship
  type columns. A fresh database gets them from ``0738_admin_export_manifest.json``;
  an existing one gets the same entries here.

The SQL bodies live in ``backend/migrations/sql/0840_*.sql`` and are rendered by
``backend.migrations.cross_project_links``.

Every step commits on its own and retries on lock timeout, and every step is
idempotent, so a failed run resumes. Downgrade refuses while a cross-project link,
type declaration, manual run, projection row or child record exists, because
dropping the columns and policies would orphan or expose them.

Revision ID: 0840_cross_project_links
Revises: 0839_field_source_projection
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

from backend.migrations import cross_project_links as links
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0840_cross_project_links"
down_revision = "0839_field_source_projection"
branch_labels = None
depends_on = None


def _columns() -> list[str]:
    return [
        f"ALTER TABLE {links.TYPES} ADD COLUMN IF NOT EXISTS from_type_project_id uuid, "
        "ADD COLUMN IF NOT EXISTS to_type_project_id uuid",
        f"ALTER TABLE {links.EDGES} ADD COLUMN IF NOT EXISTS from_entity_project_id uuid, "
        "ADD COLUMN IF NOT EXISTS to_entity_project_id uuid",
        f"ALTER TABLE {links.PROJECTION_EDGES} ADD COLUMN IF NOT EXISTS from_entity_project_id "
        "uuid, ADD COLUMN IF NOT EXISTS to_entity_project_id uuid",
        f"ALTER TABLE {links.PROJECTION_NODES} ADD COLUMN IF NOT EXISTS entity_project_id uuid",
        f"ALTER TABLE {links.PROJECTION_RUNS} ADD COLUMN IF NOT EXISTS from_entity_project_id "
        "uuid, ADD COLUMN IF NOT EXISTS to_entity_project_id uuid",
        "ALTER TABLE tabular_materialization_join_preparation_cursors "
        "ADD COLUMN IF NOT EXISTS match_digest varchar(64) NOT NULL DEFAULT ''",
        f"CREATE TABLE IF NOT EXISTS {links.PRESENCE_TABLE} ("
        "project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE)",
        f"REVOKE ALL ON {links.PRESENCE_TABLE} FROM PUBLIC",
        *(
            links.add_constraint(links.TYPES, name, body)
            for name, body in links.TYPE_CONSTRAINTS.items()
        ),
    ]


def _install_functions() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(links.sql_file("0840_relationship_endpoint_stamp.template.sql"))
    op.execute(links.sql_file("0840_manual_run_stamp.sql"))
    op.execute(links.sql_file("0840_relationship_type_projects.sql"))
    op.execute(links.sql_file("0840_cross_project_functions.template.sql"))
    op.execute(links.sql_file("0840_write_stamps.sql"))
    # No presence backfill: only the stamp trigger writes a non-NULL stamp, and the
    # same trigger call records the edge's project, so the presence row commits with
    # the edge and a resumed run finds every stamped edge's project already listed.


def _policies_and_triggers() -> list[str]:
    return [
        f"CREATE OR REPLACE TRIGGER {links.TYPE_CHECK_TRIGGER} BEFORE INSERT OR UPDATE OF "
        "project_id, tenant_id, from_type_project_id, to_type_project_id "
        f"ON {links.TYPES} FOR EACH ROW EXECUTE FUNCTION {links.TYPE_CHECK_FUNCTION}",
        links.policy_step(
            links.PROJECTION_EDGES,
            links.EDGE_POLICY,
            links.edge_policy_expression(links.PROJECTION_EDGES),
        ),
        links.guard_trigger(links.GUARD_STAMPED_COLUMNS),
        f"CREATE OR REPLACE TRIGGER {links.NODE_STAMP_TRIGGER} BEFORE INSERT OR UPDATE OF "
        f"entity_id, projection_id, entity_project_id ON {links.PROJECTION_NODES} "
        f"FOR EACH ROW EXECUTE FUNCTION {links.NODE_STAMP_FUNCTION}",
        links.policy_step(
            links.PROJECTION_NODES, links.NODE_POLICY, links.node_policy_expression()
        ),
        f"CREATE OR REPLACE TRIGGER {links.RUN_STAMP_TRIGGER} BEFORE INSERT OR UPDATE "
        f"ON {links.PROJECTION_RUNS} FOR EACH ROW EXECUTE FUNCTION {links.RUN_STAMP_FUNCTION}",
        links.policy_step(
            links.PROJECTION_RUNS, links.EDGE_POLICY, links.manual_run_policy_expression()
        ),
        "ALTER TABLE tabular_materialization_prepared_join_matches ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE tabular_materialization_join_preparation_cursors ENABLE ROW LEVEL SECURITY",
        *(links.child_register_trigger(table) for table in links.CHILD_ENDPOINT_COLUMNS),
        *(links.child_policy_step(table) for table in links.CHILD_TABLES),
    ]


# (table label, column, column it follows) in the tenant export manifest.
_EXPORT_COLUMNS = (
    ("relationship_type_definitions", "from_type_project_id", "to_entity_type"),
    ("relationship_type_definitions", "to_type_project_id", "from_type_project_id"),
    ("entity_relationships", "from_entity_project_id", "valid_to"),
    ("entity_relationships", "to_entity_project_id", "from_entity_project_id"),
)


def _add_export_columns() -> None:
    """Splice each column in after its anchor; without the anchor, append it."""

    for label, column, previous in _EXPORT_COLUMNS:
        op.execute(
            "UPDATE lodge_private.admin_export_manifest SET columns = "
            f"CASE WHEN '{previous}' = ANY(columns) THEN "
            f"columns[1:array_position(columns, '{previous}')] || ARRAY['{column}'] || "
            f"columns[array_position(columns, '{previous}') + 1:] "
            f"ELSE columns || ARRAY['{column}'] END "
            f"WHERE mode = 'tenant' AND label = '{label}' "
            f"AND NOT ('{column}' = ANY(columns))"
        )


def _remove_export_columns() -> None:
    for label, column, _previous in _EXPORT_COLUMNS:
        op.execute(
            "UPDATE lodge_private.admin_export_manifest "
            f"SET columns = array_remove(columns, '{column}') "
            f"WHERE mode = 'tenant' AND label = '{label}'"
        )


def upgrade() -> None:
    # Before the child policies, so the audits they would slow are index-only throughout.
    links.swap_covering_indexes(restore=False)
    execute_with_lock_retries(op, _columns())
    # Validation scans the small types table and holds only SHARE UPDATE EXCLUSIVE.
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {links.TYPES} VALIDATE CONSTRAINT {name}"
            for name in links.TYPE_CONSTRAINTS
        ],
    )
    _install_functions()
    execute_with_lock_retries(
        op,
        [
            f"CREATE OR REPLACE TRIGGER {links.STAMP_TRIGGER} BEFORE INSERT OR UPDATE OF "
            "from_entity_id, to_entity_id, project_id, from_entity_project_id, "
            f"to_entity_project_id ON {links.EDGES} FOR EACH ROW EXECUTE FUNCTION "
            f"{links.STAMP_FUNCTION}",
            links.policy_step(
                links.EDGES, links.EDGE_POLICY, links.edge_policy_expression(links.EDGES)
            ),
        ],
    )
    execute_with_lock_retries(op, _policies_and_triggers())
    _add_export_columns()
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(links.guard_definition(restore=False))
    op.execute(links.property_search_definition(restore=False))
    op.execute(links.graph_complete_definition(restore=False))
    links.drop_invalid_indexes()
    with op.get_context().autocommit_block():
        for name, (table, definition) in links.INDEXES.items():
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} {definition}")


def _count(sql: str) -> int:
    return int(op.get_bind().execute(text(sql)).scalar_one())


def _refuse_while_linked() -> None:
    links_count = _count(
        f"SELECT count(*) FROM {links.EDGES} "
        "WHERE from_entity_project_id IS NOT NULL OR to_entity_project_id IS NOT NULL"
    )
    declared = _count(
        f"SELECT count(*) FROM {links.TYPES} "
        "WHERE from_type_project_id IS NOT NULL OR to_type_project_id IS NOT NULL"
    )
    runs = _count(
        f"SELECT count(*) FROM {links.PROJECTION_RUNS} "
        "WHERE from_entity_project_id IS NOT NULL OR to_entity_project_id IS NOT NULL"
    )
    projected = _count(
        f"SELECT (SELECT count(*) FROM {links.PROJECTION_NODES} "
        "WHERE entity_project_id IS NOT NULL) + (SELECT count(*) FROM "
        f"{links.PROJECTION_EDGES} "
        "WHERE from_entity_project_id IS NOT NULL OR to_entity_project_id IS NOT NULL)"
    )
    children = sum(_count(_foreign_children(table)) for table in links.CHILD_ENDPOINT_COLUMNS)
    if links_count or declared or runs or projected or children:
        raise RuntimeError(
            f"cannot downgrade past 0840: {links_count} cross-project relationship(s), "
            f"{declared} relationship type(s) with a cross-project side, {runs} "
            f"cross-project manual run(s), {projected} projection row(s) of another "
            f"project and {children} child record(s) naming another project's entity "
            "exist. Remove them first."
        )


def _foreign_children(table: str) -> str:
    """Child rows naming an entity of another project. Only a listed project has any."""

    endpoints = ", ".join(f"c.{column}" for column in links.CHILD_ENDPOINT_COLUMNS[table])
    return (
        f"SELECT count(*) FROM {table} c "
        f"WHERE c.project_id IN (SELECT project_id FROM {links.PRESENCE_TABLE}) "
        "AND EXISTS (SELECT 1 FROM entities e "
        f"WHERE e.id = ANY (ARRAY[{endpoints}]) AND e.project_id <> c.project_id)"
    )


def downgrade() -> None:
    _refuse_while_linked()
    _remove_export_columns()
    links.swap_covering_indexes(restore=True)
    with op.get_context().autocommit_block():
        for name in links.INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(links.guard_definition(restore=True))
    op.execute(links.property_search_definition(restore=True))
    op.execute(links.graph_complete_definition(restore=True))
    execute_with_lock_retries(
        op,
        [
            *(
                f"DROP POLICY IF EXISTS {links.CHILD_POLICY} ON {table}"
                for table in links.CHILD_TABLES
            ),
            *(
                f"DROP TRIGGER IF EXISTS {links.CHILD_REGISTER_TRIGGER} ON {table}"
                for table in links.CHILD_ENDPOINT_COLUMNS
            ),
            f"DROP FUNCTION IF EXISTS {links.CHILD_REGISTER_FUNCTION}",
            f"DROP TRIGGER IF EXISTS {links.NODE_STAMP_TRIGGER} ON {links.PROJECTION_NODES}",
            f"DROP FUNCTION IF EXISTS {links.NODE_STAMP_FUNCTION}",
            links.guard_trigger(links.GUARD_TRIGGER_COLUMNS),
            "ALTER TABLE tabular_materialization_prepared_join_matches DISABLE ROW LEVEL SECURITY",
            "ALTER TABLE tabular_materialization_join_preparation_cursors "
            "DISABLE ROW LEVEL SECURITY",
            "ALTER TABLE tabular_materialization_join_preparation_cursors "
            "DROP COLUMN IF EXISTS match_digest",
            f"DROP POLICY IF EXISTS {links.EDGE_POLICY} ON {links.PROJECTION_EDGES}",
            f"DROP POLICY IF EXISTS {links.NODE_POLICY} ON {links.PROJECTION_NODES}",
            f"DROP POLICY IF EXISTS {links.EDGE_POLICY} ON {links.PROJECTION_RUNS}",
            f"DROP TRIGGER IF EXISTS {links.RUN_STAMP_TRIGGER} ON {links.PROJECTION_RUNS}",
            f"DROP FUNCTION IF EXISTS {links.RUN_STAMP_FUNCTION}",
            f"ALTER TABLE {links.PROJECTION_RUNS} DROP COLUMN IF EXISTS from_entity_project_id, "
            "DROP COLUMN IF EXISTS to_entity_project_id",
            f"ALTER TABLE {links.PROJECTION_EDGES} DROP COLUMN IF EXISTS from_entity_project_id, "
            "DROP COLUMN IF EXISTS to_entity_project_id",
            f"ALTER TABLE {links.PROJECTION_NODES} DROP COLUMN IF EXISTS entity_project_id",
            f"DROP POLICY IF EXISTS {links.EDGE_POLICY} ON {links.EDGES}",
            *(f"DROP FUNCTION IF EXISTS {name}" for name in links.POLICY_FUNCTIONS),
            f"DROP TRIGGER IF EXISTS {links.STAMP_TRIGGER} ON {links.EDGES}",
            f"DROP FUNCTION IF EXISTS {links.STAMP_FUNCTION}",
            f"DROP TRIGGER IF EXISTS {links.TYPE_CHECK_TRIGGER} ON {links.TYPES}",
            f"DROP FUNCTION IF EXISTS {links.TYPE_CHECK_FUNCTION}",
            *(
                f"DROP FUNCTION IF EXISTS {name}"
                for name in links.DEFINER_FUNCTIONS
                if name not in links.POLICY_FUNCTIONS
            ),
            f"DROP TYPE IF EXISTS {links.ENTITY_READ_INPUTS_TYPE}",
            f"DROP TABLE IF EXISTS {links.PRESENCE_TABLE}",
            *(
                f"ALTER TABLE {links.TYPES} DROP CONSTRAINT IF EXISTS {name}"
                for name in links.TYPE_CONSTRAINTS
            ),
            f"ALTER TABLE {links.EDGES} DROP COLUMN IF EXISTS from_entity_project_id, "
            "DROP COLUMN IF EXISTS to_entity_project_id",
            f"ALTER TABLE {links.TYPES} DROP COLUMN IF EXISTS from_type_project_id, "
            "DROP COLUMN IF EXISTS to_type_project_id",
        ],
    )
