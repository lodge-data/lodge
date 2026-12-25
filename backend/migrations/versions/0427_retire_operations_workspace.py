"""Fold operations_workspaces into ontology_workspaces.

The two workspaces edited the same object types, action types, and rules
through two UIs and two agent tools. Ontology Studio absorbed Operations, so
the rows have to move with it.

The migration preserves each row's id. That is what makes it cheap: no table
has a foreign key to ``operations_workspaces``, and the only unique index on
``ontology_workspaces`` is its primary key, so the copy cannot collide and the
polymorphic ``(asset_kind, asset_id)`` references stay valid with only the
kind rewritten. There is no ``(project_id, name)`` uniqueness on the
destination, so a project that ends up with two identically named workspaces
is legal rather than an error.

The kind rewrite is driven off ``information_schema`` rather than a
hand-written table list. 27 tables carry ``asset_kind`` today and several also
carry ``source_asset_kind``; typing that list by hand invites missing one, and
a missed table does not fail loudly, it silently orphans references to a kind
that no longer resolves. Every rewritten table and its row count is logged so
the result is auditable rather than assumed.

Verify against a restored copy of a database that actually holds operations
workspaces, not a fresh one. A fresh database has none of the rows this exists
to carry, so it proves only that the SQL parses.

Revision ID: 0427
Revises: 0426
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0427"
down_revision = "0426"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

OLD_KIND = "operations_workspace"
NEW_KIND = "ontology_workspace"

# The columns that carry a polymorphic asset kind. Discovered rather than
# listed so a table added since this was written is still rewritten.
KIND_COLUMNS = ("asset_kind", "source_asset_kind")

# Columns shared by both workspace tables. Named explicitly rather than using
# SELECT * so a column added to one table but not the other fails at review
# time instead of at 3am on a customer database.
# Conversation tabs, seeded conversations, and workspace snapshots all name a
# workspace kind in a CHECK constraint. Their rows point at ids the copy
# preserved, so retargeting the kind keeps every one of them resolving.
_KIND_ROWS = (
    ("conversation_workspace_tabs", "workspace_kind"),
    ("conversations", "seeded_workspace_kind"),
    ("workspace_snapshots", "workspace_kind"),
)

_SEED_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'publication', 'bi_workspace', 'workflow_automation', 'ontology', 'app'"
)
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'ontology', 'app'"
)
_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'ontology', 'publication', 'bi_workspace', 'workflow_automation', 'app'"
)

COPIED_COLUMNS = (
    "id",
    "project_id",
    "project_branch_id",
    "name",
    "description",
    "settings_json",
    "created_by",
    "created_at",
    "updated_at",
    "archived_at",
    "tenant_id",
)


def _tables_with(bind: sa.engine.Connection, column: str) -> list[str]:
    # Restricted to base tables on purpose. ``information_schema.columns``
    # also lists views, and issuing an UPDATE against one would either abort
    # the migration or write through an updatable view to rows this has
    # already rewritten under their real table.
    rows = bind.execute(
        sa.text(
            """
            SELECT c.table_name
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON t.table_schema = c.table_schema
             AND t.table_name = c.table_name
            WHERE c.table_schema = current_schema()
              AND t.table_type = 'BASE TABLE'
              AND c.column_name = :column
            ORDER BY c.table_name
            """
        ),
        {"column": column},
    )
    return [row[0] for row in rows]


def _check_constraint_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    return any(c["name"] == name for c in sa.inspect(bind).get_check_constraints(table))


def _replace_check_constraint(table: str, name: str, condition: str) -> None:
    if _check_constraint_exists(table, name):
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def _rewrite_kind(bind: sa.engine.Connection, *, old: str, new: str) -> None:
    for column in KIND_COLUMNS:
        for table in _tables_with(bind, column):
            result = bind.execute(
                sa.text(
                    f'UPDATE "{table}" SET {column} = :new WHERE {column} = :old'  # noqa: S608
                ),
                {"new": new, "old": old},
            )
            if result.rowcount:
                logger.info(
                    "0427: rewrote %s.%s on %s rows (%s -> %s)",
                    table,
                    column,
                    result.rowcount,
                    old,
                    new,
                )


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("operations_workspaces"):
        # Already retired, or a database built after the merge.
        return

    columns = ", ".join(COPIED_COLUMNS)
    copied = bind.execute(
        sa.text(
            f"""
            INSERT INTO ontology_workspaces ({columns})
            SELECT {columns} FROM operations_workspaces
            ON CONFLICT (id) DO NOTHING
            """  # noqa: S608
        )
    ).rowcount
    logger.info("0427: copied %s operations workspaces into ontology_workspaces", copied)

    _rewrite_kind(bind, old=OLD_KIND, new=NEW_KIND)

    # The workspace-kind columns use the short name, not the asset kind, so
    # they are rewritten separately. Rows first, then the constraint: the
    # other order would reject the very rows it is about to be widened for.
    for table, column in _KIND_ROWS:
        if not sa.inspect(bind).has_table(table):
            continue
        result = bind.execute(
            sa.text(
                f'UPDATE "{table}" SET {column} = :new WHERE {column} = :old'  # noqa: S608
            ),
            {"new": "ontology", "old": "operations"},
        )
        if result.rowcount:
            logger.info("0427: retargeted %s.%s on %s rows", table, column, result.rowcount)

    _replace_check_constraint(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_KINDS})",
    )
    _replace_check_constraint(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS})",
    )
    _replace_check_constraint(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS})",
    )

    # The settings guard followed the rows. Operations workspaces carried a
    # fail-closed provenance trigger on settings_json; ontology workspaces did
    # not, so without this the migrated rows would lose a protection they had.
    op.execute(
        "DROP TRIGGER IF EXISTS trg_operations_workspaces_provenance_guard ON operations_workspaces"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_ontology_workspaces_provenance_guard ON ontology_workspaces"
    )
    op.execute(
        """
        CREATE TRIGGER trg_ontology_workspaces_provenance_guard
        BEFORE UPDATE OF settings_json
        ON ontology_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('ontology_workspace', 'id')
        """
    )

    op.drop_table("operations_workspaces")


def downgrade() -> None:
    """Recreate the empty table and drop the trigger. Not a true inverse.

    The rows are deliberately left in ``ontology_workspaces``. Once the copy
    preserved ids, a workspace created in the Studio after the merge is
    indistinguishable from one that arrived from Operations, so there is no
    predicate that moves the right rows back. The kind rewrite is left alone
    for the same reason: reversing it would relabel every genuine ontology
    workspace reference as an operations one, which is worse than an
    incomplete downgrade.

    Recovering the split needs a restore, not this function.
    """
    op.create_table(
        "operations_workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_branch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id"),
            nullable=True,
        ),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "settings_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_ontology_workspaces_provenance_guard ON ontology_workspaces"
    )
    logger.warning(
        "0427 downgrade: operations_workspaces recreated empty. Migrated rows "
        "stay in ontology_workspaces and keep the ontology_workspace asset "
        "kind; recovering the split requires a restore."
    )
