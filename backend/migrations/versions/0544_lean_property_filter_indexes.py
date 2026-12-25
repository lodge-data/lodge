"""Remove redundant target payloads from branch-visible property filter indexes.

Revision ID: 0544
Revises: 0543
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import replace_index_concurrently

revision = "0544"
down_revision = "0543"
branch_labels = None
depends_on = None

_TYPES = ("text", "number", "date", "boolean")


def _replace(kind: str, *, include_targets: bool) -> None:
    name = f"ix_ontology_prop_values_{kind}"
    expression = "md5(value_text)" if kind == "text" else f"value_{kind}"
    expected = (
        ".ontology_property_values using btree ",
        f"(project_id, tenant_id, property_name, {expression})",
        f"where (value_{kind} is not null)",
    )
    if include_targets:
        expected += ("include (entity_id, relationship_id)",)
    replace_index_concurrently(
        op,
        index_name=name,
        replacement_name=f"{name}_{'legacy' if include_targets else 'compact'}_build",
        table_name="ontology_property_values",
        columns=["project_id", "tenant_id", "property_name", sa.text(expression)],
        include=["entity_id", "relationship_id"] if include_targets else None,
        where=sa.text(f"value_{kind} IS NOT NULL"),
        expected_fragments=expected,
        unexpected_fragments=("unique index", "::uuid")
        + (() if include_targets else (" include ",)),
    )


def upgrade() -> None:
    # Readers need branch/value columns from the heap; included target IDs do
    # not cover those reads. Keep identical keys/predicates for rolling fleets.
    for kind in _TYPES:
        _replace(kind, include_targets=False)


def downgrade() -> None:
    for kind in reversed(_TYPES):
        _replace(kind, include_targets=True)
