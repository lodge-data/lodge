"""Owner-privileged operations the non-owner runtime role may request.

The runtime role (``lodge_app``) owns no table, so it cannot run DDL, TRUNCATE,
or ANALYZE. A few runtime paths legitimately need those: transform outputs and
DataTable deletes create and drop per-asset tables, the vector store creates
its collection tables, scratch reclamation truncates six transient tables, and
planner-statistics refreshes ANALYZE shared tables. Each is exposed here as one
SECURITY DEFINER function that runs inside the caller's transaction, so a
failure still rolls back atomically, and that validates its arguments so it can
do exactly one narrow thing:

* asset tables: only names in the DataTable namespace
  ``data_<8 alnum>_<name>``, built-in or extension column types only, and a
  drop refuses any relation the owner does not own;
* vector collections: create a missing collection-shaped table, and index a
  table only when it has a ``vector`` embedding column;
* scratch truncation: the fixed set of transient materialization tables;
* ANALYZE: permanent tables in ``public`` only.

Every function pins ``search_path`` (with the caller's temporary schema last)
and is executable by the owner and the provisioned runtime role only.

Revision ID: 0630
Revises: 0629
"""

from alembic import op

revision = "0630"
down_revision = "0629"
branch_labels = None
depends_on = None

# pg_temp is named last on purpose: left out, Postgres searches the caller's
# temporary schema FIRST for relations, so a caller could shadow pg_class or
# pg_attribute with a temp table and steer every catalog check below.
_DEFINER = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"
# The DataTable physical-name namespace; mirrors sql_safety.PG_DATA_TABLE_RE.
_ASSET_NAME = "'^data_[a-z0-9]{8}_[a-z0-9_]{1,40}$'"
_SCRATCH_TABLES = (
    "tabular_materialization_prepared_join_matches",
    "tabular_materialization_run_relationship_observations",
    "tabular_materialization_run_deferred_edges",
    "tabular_materialization_run_keys",
    "tabular_materialization_run_entities",
    "tabular_materialization_prepared_rows",
)
_SCRATCH_ARRAY = "ARRAY[" + ", ".join(f"'{name}'" for name in _SCRATCH_TABLES) + "]"

_FUNCTIONS = {
    "lodge_create_asset_table(text, text[], text[])": f"""
CREATE OR REPLACE FUNCTION public.lodge_create_asset_table(
    p_name text, p_columns text[], p_types text[]
) RETURNS void {_DEFINER} AS $fn$
DECLARE
    i integer;
    resolved regtype;
    definitions text := '';
BEGIN
    IF p_name !~ {_ASSET_NAME} THEN
        RAISE EXCEPTION 'not an asset table name: %', p_name USING ERRCODE = '42501';
    END IF;
    IF coalesce(cardinality(p_columns), 0) = 0
       OR cardinality(p_columns) <> coalesce(cardinality(p_types), 0) THEN
        RAISE EXCEPTION 'asset table needs matching column names and types'
            USING ERRCODE = '22023';
    END IF;
    FOR i IN 1 .. cardinality(p_columns) LOOP
        IF p_columns[i] IS NULL OR length(p_columns[i]) NOT BETWEEN 1 AND 63 THEN
            RAISE EXCEPTION 'invalid asset column name' USING ERRCODE = '22023';
        END IF;
        IF p_types[i] IS NULL
           OR p_types[i] !~ '^[A-Za-z][A-Za-z0-9 _]*(\\([A-Za-z0-9_, ]+\\))?(\\[\\])?$' THEN
            RAISE EXCEPTION 'invalid asset column type: %', p_types[i]
                USING ERRCODE = '22023';
        END IF;
        resolved := to_regtype(p_types[i]);
        IF resolved IS NULL OR (
            SELECT typnamespace FROM pg_type WHERE oid = resolved
        ) NOT IN ('pg_catalog'::regnamespace, 'public'::regnamespace) THEN
            RAISE EXCEPTION 'asset column type not allowed: %', p_types[i]
                USING ERRCODE = '42501';
        END IF;
        definitions := definitions
            || CASE WHEN i > 1 THEN ', ' ELSE '' END
            || format('%I %s', p_columns[i], p_types[i]);
    END LOOP;
    EXECUTE format('CREATE TABLE public.%I (%s)', p_name, definitions);
END
$fn$""",
    "lodge_drop_asset_table(text)": f"""
CREATE OR REPLACE FUNCTION public.lodge_drop_asset_table(p_name text)
RETURNS void {_DEFINER} AS $fn$
DECLARE
    owner_name name;
BEGIN
    IF p_name !~ {_ASSET_NAME} THEN
        RAISE EXCEPTION 'not an asset table name: %', p_name USING ERRCODE = '42501';
    END IF;
    SELECT pg_get_userbyid(c.relowner) INTO owner_name
    FROM pg_class c
    WHERE c.relnamespace = 'public'::regnamespace AND c.relname = p_name AND c.relkind = 'r';
    IF owner_name IS NULL THEN
        RETURN;
    END IF;
    IF owner_name <> current_user THEN
        RAISE EXCEPTION 'asset table % is not owned by the schema owner', p_name
            USING ERRCODE = '42501';
    END IF;
    EXECUTE format('DROP TABLE public.%I', p_name);
END
$fn$""",
    "lodge_ensure_vector_collection(text, integer, integer)": f"""
CREATE OR REPLACE FUNCTION public.lodge_ensure_vector_collection(
    p_name text, p_dimension integer, p_index_max_dimension integer
) RETURNS void {_DEFINER} AS $fn$
DECLARE
    index_name text := 'idx_' || p_name || '_embedding';
BEGIN
    IF p_name !~ '^[a-z_][a-z0-9_]{{0,62}}$' OR length(index_name) > 63 THEN
        RAISE EXCEPTION 'invalid vector collection name: %', p_name USING ERRCODE = '22023';
    END IF;
    IF p_dimension IS NULL OR p_dimension <= 0 THEN
        RAISE EXCEPTION 'vector dimension must be positive' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        RAISE EXCEPTION 'the vector extension is not installed' USING ERRCODE = '0A000';
    END IF;
    IF to_regclass(format('public.%I', p_name)) IS NULL THEN
        EXECUTE format(
            'CREATE TABLE public.%I (id TEXT PRIMARY KEY, embedding vector(%s), '
            'metadata JSONB NOT NULL DEFAULT ''{{}}''::jsonb, content TEXT NOT NULL DEFAULT '''')',
            p_name, p_dimension
        );
    END IF;
    IF p_dimension <= p_index_max_dimension
       AND to_regclass(format('public.%I', index_name)) IS NULL AND EXISTS (
        SELECT 1
        FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
        WHERE a.attrelid = to_regclass(format('public.%I', p_name))
          AND a.attname = 'embedding' AND NOT a.attisdropped AND t.typname = 'vector'
    ) THEN
        EXECUTE format(
            'CREATE INDEX %I ON public.%I '
            'USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)',
            index_name, p_name
        );
    END IF;
END
$fn$""",
    "lodge_truncate_materialization_scratch()": f"""
CREATE OR REPLACE FUNCTION public.lodge_truncate_materialization_scratch()
RETURNS boolean {_DEFINER} AS $fn$
DECLARE
    scratch text[] := {_SCRATCH_ARRAY};
    targets text;
    name text;
    occupied boolean;
BEGIN
    SELECT string_agg(format('public.%I', t), ', ') INTO targets FROM unnest(scratch) t;
    EXECUTE format('LOCK TABLE %s IN ACCESS EXCLUSIVE MODE', targets);
    -- Every scratch table's primary key starts with (run_id, generation), so
    -- each emptiness check descends the btree instead of scanning the heap.
    FOREACH name IN ARRAY scratch LOOP
        EXECUTE format(
            'SELECT EXISTS (SELECT 1 FROM public.%I ORDER BY run_id, generation LIMIT 1)', name
        ) INTO occupied;
        IF occupied THEN
            RETURN false;
        END IF;
    END LOOP;
    EXECUTE format('TRUNCATE TABLE %s', targets);
    RETURN true;
END
$fn$""",
    "lodge_analyze_table(text)": f"""
CREATE OR REPLACE FUNCTION public.lodge_analyze_table(p_table text)
RETURNS void {_DEFINER} AS $fn$
BEGIN
    IF p_table !~ '^[a-z_][a-z0-9_]{{0,62}}$' OR NOT EXISTS (
        SELECT 1 FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relname = p_table
          AND c.relkind IN ('r', 'p') AND c.relpersistence IN ('p', 'u')
    ) THEN
        RAISE EXCEPTION 'not an analyzable public table: %', p_table USING ERRCODE = '42501';
    END IF;
    EXECUTE format('ANALYZE public.%I', p_table);
END
$fn$""",
}


def upgrade():
    for signature, definition in _FUNCTIONS.items():
        op.execute(definition)
        # The runtime role receives EXECUTE through the default privileges
        # that role provisioning sets (backend.core.db.app_role).
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


def downgrade():
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")
