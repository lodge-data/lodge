"""Refresh entity search terms once per bulk update statement.

Revision ID: 0524
Revises: 0523
"""

from __future__ import annotations

from alembic import op

revision = "0524"
down_revision = "0523"
branch_labels = None
depends_on = None


_SEARCH_COLUMNS_CHANGED = """
old_entity.canonical_name IS DISTINCT FROM new_entity.canonical_name
OR old_entity.aliases IS DISTINCT FROM new_entity.aliases
OR old_entity.mention_count IS DISTINCT FROM new_entity.mention_count
OR old_entity.archived_at IS DISTINCT FROM new_entity.archived_at
OR old_entity.project_id IS DISTINCT FROM new_entity.project_id
OR old_entity.tenant_id IS DISTINCT FROM new_entity.tenant_id
"""


def upgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms_update ON entities")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION lodge_refresh_entity_search_terms_bulk_update()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
          DELETE FROM entity_search_terms AS search_term
          USING old_entities AS old_entity, new_entities AS new_entity
          WHERE old_entity.id = new_entity.id
            AND search_term.entity_id = new_entity.id
            AND ({_SEARCH_COLUMNS_CHANGED});

          INSERT INTO entity_search_terms (
            entity_id, project_id, tenant_id, search_text, term_kind,
            mention_count, archived_at
          )
          SELECT
            new_entity.id,
            new_entity.project_id,
            new_entity.tenant_id,
            term.search_text,
            term.term_kind,
            COALESCE(new_entity.mention_count, 0),
            new_entity.archived_at
          FROM old_entities AS old_entity
          JOIN new_entities AS new_entity ON new_entity.id = old_entity.id
          CROSS JOIN LATERAL (
            SELECT 'canonical'::text AS term_kind,
                   nullif(trim(new_entity.canonical_name), '') AS search_text
            UNION
            SELECT 'alias'::text AS term_kind, nullif(trim(alias_value), '') AS search_text
            FROM unnest(COALESCE(new_entity.aliases, ARRAY[]::varchar[])) AS alias_value
          ) AS term
          WHERE ({_SEARCH_COLUMNS_CHANGED})
            AND new_entity.archived_at IS NULL
            AND term.search_text IS NOT NULL
          ON CONFLICT (entity_id, term_kind, search_text) DO UPDATE
          SET project_id = EXCLUDED.project_id,
              tenant_id = EXCLUDED.tenant_id,
              mention_count = EXCLUDED.mention_count,
              archived_at = EXCLUDED.archived_at;

          RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_entities_refresh_search_terms_update
        AFTER UPDATE ON entities
        REFERENCING OLD TABLE AS old_entities NEW TABLE AS new_entities
        FOR EACH STATEMENT
        EXECUTE FUNCTION lodge_refresh_entity_search_terms_bulk_update()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms_update ON entities")
    op.execute("DROP FUNCTION IF EXISTS lodge_refresh_entity_search_terms_bulk_update()")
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
