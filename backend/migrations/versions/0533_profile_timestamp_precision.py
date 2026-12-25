"""Repair profile helpers on databases that applied an early 0530."""

from alembic import op

revision = "0533"
down_revision = "0532"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE EXTENSION IF NOT EXISTS pgcrypto;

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
            ELSE to_char(value AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') END
            || '+00:00'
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
    # These definitions also match the final 0530 contract. Keep the corrected
    # precision when reverting the repair revision; 0530 owns helper removal.
    pass
