"""Add PostgreSQL helpers used by native profile consolidation."""

from __future__ import annotations

from alembic import op

revision = "0530"
down_revision = "0529"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE EXTENSION IF NOT EXISTS pgcrypto;

        -- 0530 previously installed a PL/pgSQL row-transition aggregate. Remove
        -- it on upgrades from that revision; v3 uses native digest functions.
        DROP AGGREGATE IF EXISTS public.lodge_profile_digest(text);
        DROP FUNCTION IF EXISTS public.lodge_profile_digest_step(bytea, text);

        CREATE OR REPLACE FUNCTION public.lodge_profile_timestamp_text(value timestamp)
        RETURNS text LANGUAGE sql IMMUTABLE STRICT
        SET search_path = pg_catalog, public AS $function$
          SELECT CASE WHEN value = date_trunc('second', value)
            THEN to_char(value, 'YYYY-MM-DD"T"HH24:MI:SS')
            ELSE to_char(value, 'YYYY-MM-DD"T"HH24:MI:SS.US') END
        $function$;

        CREATE OR REPLACE FUNCTION public.lodge_profile_timestamptz_text(value timestamptz)
        RETURNS text LANGUAGE sql IMMUTABLE STRICT
        SET search_path = pg_catalog, public AS $function$
          SELECT CASE WHEN value = date_trunc('second', value)
            THEN to_char(value AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS')
          ELSE to_char(value AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') END || '+00:00'
        $function$;

        CREATE OR REPLACE FUNCTION public.lodge_profile_json_string(value text)
        RETURNS text LANGUAGE sql IMMUTABLE STRICT
        SET search_path = pg_catalog, public AS $function$
          SELECT CASE WHEN value ~ '[^[:ascii:]]' THEN public.lodge_json_string(value)
            ELSE to_json(value)::text END
        $function$;
        """
    )


def downgrade() -> None:
    op.execute("DROP AGGREGATE IF EXISTS public.lodge_profile_digest(text)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_profile_digest_step(bytea, text)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_profile_timestamptz_text(timestamptz)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_profile_timestamp_text(timestamp)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_profile_json_string(text)")
