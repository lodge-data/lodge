"""Hide only the fields a reader lacks, not every copy of the record.

A person who may open a record but not one of its fields keeps the record in
search, graphs, maps, workspaces, filters and value menus; only the rows that
carry a hidden field's value are withheld.

Revision ID: 0959_field_scoped_mirror_reads
Revises: 0958_table_version_storage_pins
"""

from pathlib import Path

from alembic import op

revision = "0959_field_scoped_mirror_reads"
down_revision = "0958_table_version_storage_pins"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0959_field_scoped_mirror_reads.sql").read_text())


def downgrade() -> None:
    op.execute((_SQL / "0959_field_scoped_mirror_reads_restore.sql").read_text())
