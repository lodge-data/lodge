"""Add maintained entity search terms for fast network search.

Large network workspaces need entity search to avoid scanning ``entities`` and
string-casting alias arrays. This creates a narrow search table with one row
per canonical name/alias, trigram-indexed on ``search_text`` and maintained by
an ``entities`` trigger.

Revision ID: 0321
Revises: 0320
"""

from alembic import op

revision = "0321"
down_revision = "0320"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        """
        DO $$
        BEGIN
          IF to_regclass('public.entity_search_terms') IS NULL
             AND EXISTS (
               SELECT 1
               FROM pg_type t
               JOIN pg_namespace n ON n.oid = t.typnamespace
               WHERE t.typname = 'entity_search_terms'
                 AND n.nspname = 'public'
             )
          THEN
            DROP TYPE public.entity_search_terms;
          END IF;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS entity_search_terms (
          entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
          project_id UUID NOT NULL,
          tenant_id UUID NULL,
          search_text TEXT NOT NULL,
          term_kind TEXT NOT NULL,
          mention_count INTEGER NOT NULL DEFAULT 0,
          archived_at TIMESTAMP WITH TIME ZONE NULL,
          PRIMARY KEY (entity_id, term_kind, search_text)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_entity_search_terms_text_trgm
        ON entity_search_terms
        USING gin (lower(search_text) gin_trgm_ops)
        WHERE archived_at IS NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_entity_search_terms_project_rank
        ON entity_search_terms (project_id, tenant_id, mention_count DESC, search_text)
        WHERE archived_at IS NULL
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION lodge_refresh_entity_search_terms()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            DELETE FROM entity_search_terms WHERE entity_id = OLD.id;
            RETURN OLD;
          END IF;

          DELETE FROM entity_search_terms WHERE entity_id = NEW.id;

          IF NEW.archived_at IS NULL THEN
            INSERT INTO entity_search_terms (
              entity_id,
              project_id,
              tenant_id,
              search_text,
              term_kind,
              mention_count,
              archived_at
            )
            SELECT
              NEW.id,
              NEW.project_id,
              NEW.tenant_id,
              term.search_text,
              term.term_kind,
              COALESCE(NEW.mention_count, 0),
              NEW.archived_at
            FROM (
              SELECT
                'canonical'::text AS term_kind,
                nullif(trim(NEW.canonical_name), '') AS search_text
              UNION
              SELECT 'alias'::text AS term_kind, nullif(trim(alias_value), '') AS search_text
              FROM unnest(COALESCE(NEW.aliases, ARRAY[]::varchar[])) AS alias_value
            ) AS term
            WHERE term.search_text IS NOT NULL
            ON CONFLICT (entity_id, term_kind, search_text) DO UPDATE
            SET
              project_id = EXCLUDED.project_id,
              tenant_id = EXCLUDED.tenant_id,
              mention_count = EXCLUDED.mention_count,
              archived_at = EXCLUDED.archived_at;
          END IF;

          RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms ON entities;
        CREATE TRIGGER trg_entities_refresh_search_terms
        AFTER INSERT OR UPDATE OR DELETE ON entities
        FOR EACH ROW
        EXECUTE FUNCTION lodge_refresh_entity_search_terms();
        """
    )
    op.execute(
        """
        INSERT INTO entity_search_terms (
          entity_id,
          project_id,
          tenant_id,
          search_text,
          term_kind,
          mention_count,
          archived_at
        )
        SELECT
          e.id,
          e.project_id,
          e.tenant_id,
          term.search_text,
          term.term_kind,
          COALESCE(e.mention_count, 0),
          e.archived_at
        FROM entities e
        CROSS JOIN LATERAL (
          SELECT 'canonical'::text AS term_kind, nullif(trim(e.canonical_name), '') AS search_text
          UNION
          SELECT 'alias'::text AS term_kind, nullif(trim(alias_value), '') AS search_text
          FROM unnest(COALESCE(e.aliases, ARRAY[]::varchar[])) AS alias_value
        ) AS term
        WHERE e.archived_at IS NULL
          AND term.search_text IS NOT NULL
        ON CONFLICT (entity_id, term_kind, search_text) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms ON entities")
    op.execute("DROP FUNCTION IF EXISTS lodge_refresh_entity_search_terms()")
    op.execute("DROP TABLE IF EXISTS entity_search_terms")
