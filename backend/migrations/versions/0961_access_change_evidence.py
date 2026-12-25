"""Keep the evidence of every ended access input, so a persona check can name its cause.

A sync that drops a source row hard-deletes the links the row made, and the
access engine then rewrites requirements and grants in place. Afterwards
nothing says which sync, row, rule or grant moved a person's access. See
``0961_access_change_evidence.sql`` for what each trigger records.

Revision ID: 0961_access_change_evidence
Revises: 0960_mapping_input_identity
"""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0961_access_change_evidence"
down_revision = "0960_mapping_input_identity"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"
_ASSETS: dict[str, str] = import_module(
    "backend.migrations.versions.0688_logical_asset_access"
)._ASSETS
_TRIGGER = "lodge_access_evidence_requirement"


def _requirement_tables() -> list[tuple[str, str, bool]]:
    """Record kinds whose table carries a project and an access requirement.

    The flag says whether the table also has ``project_branch_id``.
    """
    present = {
        row[0]: bool(row[1])
        for row in op.get_bind().execute(
            text(
                "SELECT table_name, bool_or(column_name = 'project_branch_id') "
                "FROM information_schema.columns WHERE table_schema = 'public' "
                "AND column_name IN ('access_tuple_id', 'project_id', 'project_branch_id') "
                "GROUP BY table_name HAVING count(DISTINCT column_name) "
                "FILTER (WHERE column_name <> 'project_branch_id') = 2"
            )
        )
    }
    return [(kind, table, present[table]) for kind, table in _ASSETS.items() if table in present]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0961_access_change_evidence.sql").read_text())
    for kind, table, branched in _requirement_tables():
        branch = "branch" if branched else "main"
        op.execute(
            f"CREATE TRIGGER {_TRIGGER} AFTER UPDATE OF access_tuple_id ON public.{table} "
            "FOR EACH ROW WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id) "
            f"EXECUTE FUNCTION lodge_private.evidence_requirement_changed('{kind}', '{branch}')"
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for _, table, _branched in _requirement_tables():
        op.execute(f"DROP TRIGGER IF EXISTS {_TRIGGER} ON public.{table}")
    op.execute("DROP TRIGGER lodge_access_evidence_grants ON public.access_principal_grants")
    op.execute("DROP TRIGGER lodge_access_evidence_archived ON public.entities")
    op.execute("DROP TRIGGER lodge_access_evidence_updated ON public.tabular_relationship_bundles")
    op.execute("DROP TRIGGER lodge_access_evidence_deleted ON public.tabular_relationship_bundles")
    op.execute("DROP TRIGGER lodge_access_evidence_deleted ON public.entity_relationships")
    for function in (
        "evidence_grant_removed()",
        "evidence_requirement_changed()",
        "evidence_record_archived()",
        "evidence_bundle_links_ended()",
        "evidence_relationships_deleted()",
        "access_evidence_actor()",
    ):
        op.execute(f"DROP FUNCTION lodge_private.{function}")
    op.execute("DROP TABLE lodge_private.access_change_evidence")
    op.execute("DROP TABLE lodge_private.access_change_evidence_start")
