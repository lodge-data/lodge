"""Avoid rebuilding entity search terms for branch-scope-only updates.

Revision ID: 0485
Revises: 0484
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0485"
down_revision: Union[str, None] = "0484"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SEARCH_COLUMNS = (
    "canonical_name, aliases, mention_count, archived_at, project_id, tenant_id"
)


def upgrade() -> None:
    # A branch merge changes only project_branch_id. The old all-column UPDATE
    # trigger deleted and rebuilt every entity's search terms anyway, turning a
    # scope transition into millions of unrelated index writes.
    op.execute("DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms ON entities")
    op.execute(
        f"""
        CREATE TRIGGER trg_entities_refresh_search_terms
        AFTER INSERT OR DELETE OR UPDATE OF {_SEARCH_COLUMNS} ON entities
        FOR EACH ROW
        EXECUTE FUNCTION lodge_refresh_entity_search_terms()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms ON entities")
    op.execute(
        """
        CREATE TRIGGER trg_entities_refresh_search_terms
        AFTER INSERT OR UPDATE OR DELETE ON entities
        FOR EACH ROW
        EXECUTE FUNCTION lodge_refresh_entity_search_terms()
        """
    )
