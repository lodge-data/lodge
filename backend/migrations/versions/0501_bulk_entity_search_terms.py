"""Refresh entity search terms once per write statement, not once per row.

Revision ID: 0501
Revises: 0500
"""

from __future__ import annotations

from alembic import op

revision = "0501"
down_revision = "0500"
branch_labels = None
depends_on = None


_INSERT_TERMS = """
INSERT INTO entity_search_terms (
  entity_id, project_id, tenant_id, search_text, term_kind,
  mention_count, archived_at
)
SELECT
  e.id,
  e.project_id,
  e.tenant_id,
  term.search_text,
  term.term_kind,
  COALESCE(e.mention_count, 0),
  e.archived_at
FROM changed_entities e
CROSS JOIN LATERAL (
  SELECT 'canonical'::text AS term_kind,
         nullif(trim(e.canonical_name), '') AS search_text
  UNION
  SELECT 'alias'::text AS term_kind, nullif(trim(alias_value), '') AS search_text
  FROM unnest(COALESCE(e.aliases, ARRAY[]::varchar[])) AS alias_value
) AS term
WHERE e.archived_at IS NULL
  AND term.search_text IS NOT NULL
ON CONFLICT (entity_id, term_kind, search_text) DO UPDATE
SET project_id = EXCLUDED.project_id,
    tenant_id = EXCLUDED.tenant_id,
    mention_count = EXCLUDED.mention_count,
    archived_at = EXCLUDED.archived_at
"""


def upgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms ON entities")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION lodge_insert_entity_search_terms_bulk()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
          {_INSERT_TERMS.replace("changed_entities", "new_entities")};
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_entities_refresh_search_terms_insert
        AFTER INSERT ON entities
        REFERENCING NEW TABLE AS new_entities
        FOR EACH STATEMENT
        EXECUTE FUNCTION lodge_insert_entity_search_terms_bulk()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_entities_refresh_search_terms_update
        AFTER UPDATE OF
          canonical_name, aliases, mention_count, archived_at, project_id, tenant_id
        ON entities
        FOR EACH ROW
        EXECUTE FUNCTION lodge_refresh_entity_search_terms()
        """
    )


def downgrade() -> None:
    for suffix in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms_{suffix} ON entities")
    op.execute("DROP FUNCTION IF EXISTS lodge_insert_entity_search_terms_bulk()")
    op.execute(
        """
        CREATE TRIGGER trg_entities_refresh_search_terms
        AFTER INSERT OR DELETE OR UPDATE OF
          canonical_name, aliases, mention_count, archived_at, project_id, tenant_id
        ON entities
        FOR EACH ROW
        EXECUTE FUNCTION lodge_refresh_entity_search_terms()
        """
    )
