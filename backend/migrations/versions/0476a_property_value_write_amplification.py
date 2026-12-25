"""Drop target indexes subsumed by unique leading-key indexes.

Revision ID: 0476a
Revises: 0476
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0476a"
down_revision: Union[str, None] = "0476"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_REDUNDANT_INDEXES = (
    ("ix_ontology_property_values_entity_id", ("entity_id",)),
    ("ix_ontology_property_values_relationship_id", ("relationship_id",)),
)


def upgrade() -> None:
    for index_name, _columns in _REDUNDANT_INDEXES:
        op.drop_index(index_name, table_name="ontology_property_values")


def downgrade() -> None:
    for index_name, columns in _REDUNDANT_INDEXES:
        op.create_index(index_name, "ontology_property_values", list(columns))
