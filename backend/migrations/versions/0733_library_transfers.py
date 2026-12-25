"""Persist cancellable Library copy/download jobs and immutable admission."""

from pathlib import Path

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0733"
down_revision = "0732"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0733_library_transfers.sql").read_text())
    # The ledger's own restrictive policies refuse runtime writes; the ordinary
    # tenant tier still has to bound every read and the system worker's writes.
    for table in tenant_tables(op.get_bind()):
        if table.name == "library_transfers":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION public.lodge_library_transfer_dependency(uuid,uuid,uuid,jsonb,jsonb,jsonb)"
    )
    op.execute("DROP FUNCTION public.lodge_library_transfer_entries(uuid,uuid,text,bigint,integer)")
    op.execute("DROP FUNCTION public.lodge_library_transfer_record(uuid,uuid,uuid,jsonb,jsonb)")
    op.execute("DROP FUNCTION public.lodge_library_transfer_dispatch_failed(uuid,uuid)")
    op.execute("DROP FUNCTION public.lodge_library_transfer_cancel(uuid,uuid)")
    op.execute("DROP FUNCTION public.lodge_library_transfer_create(uuid,uuid,jsonb)")
    op.execute("DROP FUNCTION lodge_private.retain_copy_evidence(uuid,text,uuid,uuid,jsonb)")
    op.execute("DROP TABLE library_transfer_entries")
    op.execute("DROP TABLE library_transfers")
    source = (Path(__file__).parents[1] / "sql" / "0730_asset_folders.sql").read_text()
    begin = source.index("CREATE FUNCTION lodge_authorize_library_call(")
    end = source.index("$fn$;", begin) + len("$fn$;")
    op.execute(source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
