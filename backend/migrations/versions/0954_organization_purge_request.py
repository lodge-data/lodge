"""Organization purge: the request, its claim, and the row walk the database runs.

``tenants.purge_requested_at`` is set when a self-serve organization's
administrator deletes the organization (``modules.tenants.self_delete``).
The request soft-deletes the tenant, ends its billing and revokes every
credential at once. The every-minute ``organization_purge_1m`` task then
removes the stored files and every row and clears the tenant. A tenant an
operator soft-deleted keeps the column NULL and waits for the operator's own
purge. The partial index keeps the task's lookup to the few tenants waiting.

``tenants.purge_claimed_at`` is the purge's lease. A purge claims the tenant
in a short transaction and releases the row lock before it deletes files, so
nothing waits on the tenant row while storage is emptied. A claim older than
the lease belongs to a run that died, and the next run takes it over.

``lodge_purge_tenant_rows`` deletes every row the tenant owns, and then the
tenant row itself, found in the
catalog rather than from the application's models, so tables created by raw
SQL and tables in ``lodge_private`` are included:

* every table in ``public`` and ``lodge_private`` with a ``tenant_id`` column,
  by tenant;
* every such table with a ``project_id`` column and no ``tenant_id``, by the
  tenant's projects;
* every table with neither that references one of those through a foreign key
  that cascades, or through one that cannot be NULL to a row itself reached
  only through such keys, by that reference. A platform-wide row that names
  a member through a key that refuses the delete stops the purge, by name.

Tables the caller names as retained are left alone. A nullable reference from
a row that is not the tenant's is set to NULL. Tables are emptied children
first, ordered by the foreign keys that refuse a delete; a cycle among them is
broken by clearing a nullable key on the tenant's own rows, and an unbreakable
cycle is an error. Delete triggers that queue new rows for the tenant are
caught by repeating the walk over every table that received rows during it.

``lodge_tenant_row_counts`` counts what is left, which is how the purge proves
it removed everything. Both run as the schema owner, because the runtime role
has no privileges in ``lodge_private``. The purge refuses a tenant that is not
soft-deleted and claimed, and the count refuses a tenant that still has a row
and is not claimed, or another tenant's projects.

Revision ID: 0954_organization_purge_request
Revises: 0953_llm_model_retired_at
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0954_organization_purge_request"
down_revision = "0953_llm_model_retired_at"
branch_labels = None
depends_on = None

# pg_temp is named last on purpose (see 0630): a caller's temporary table must
# never shadow the catalog the walk reads.
_SEARCH_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = "LANGUAGE plpgsql SECURITY DEFINER " + _SEARCH_PATH

_HELPERS = {
    "lodge_private.purge_fk_columns(oid, smallint[])": """
CREATE OR REPLACE FUNCTION lodge_private.purge_fk_columns(p_rel oid, p_keys smallint[])
RETURNS text LANGUAGE sql STABLE """
    + _SEARCH_PATH
    + """ AS $fn$
    SELECT string_agg(quote_ident(a.attname), ', ' ORDER BY k.ord)
    FROM unnest(p_keys) WITH ORDINALITY AS k(attnum, ord)
    JOIN pg_attribute a ON a.attrelid = p_rel AND a.attnum = k.attnum
$fn$""",
    "lodge_private.purge_is_retained(oid, text[])": """
CREATE OR REPLACE FUNCTION lodge_private.purge_is_retained(p_rel oid, p_retained text[])
RETURNS boolean LANGUAGE sql STABLE """
    + _SEARCH_PATH
    + """ AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.oid = p_rel AND (
            n.nspname || '.' || c.relname = ANY(p_retained)
            OR (n.nspname = 'public' AND c.relname = ANY(p_retained))
        )
    )
$fn$""",
    "lodge_private.purge_rows_inserted(oid)": """
CREATE OR REPLACE FUNCTION lodge_private.purge_rows_inserted(p_rel oid)
RETURNS bigint LANGUAGE sql STABLE """
    + _SEARCH_PATH
    + """ AS $fn$
    -- Rows this transaction inserted into the table, or into its partitions.
    -- pg_partition_tree lists nothing for a table that is not partitioned.
    SELECT pg_stat_get_xact_tuples_inserted(p_rel) + coalesce((
        SELECT sum(pg_stat_get_xact_tuples_inserted(t.relid))
        FROM pg_partition_tree(p_rel) t WHERE t.relid <> p_rel
    ), 0)
$fn$""",
    "lodge_private.tenant_keyed_tables(uuid, uuid[], text[])": """
CREATE OR REPLACE FUNCTION lodge_private.tenant_keyed_tables(
    p_tenant uuid, p_projects uuid[], p_retained text[]
) RETURNS TABLE(rel oid, predicate text, retained boolean) LANGUAGE sql STABLE """
    + _SEARCH_PATH
    + """ AS $fn$
    SELECT c.oid,
           CASE WHEN bool_or(a.attname = 'tenant_id')
                THEN format('tenant_id = %L::uuid', p_tenant)
                ELSE format('project_id = ANY(%L::uuid[])', coalesce(p_projects, '{}'))
           END,
           lodge_private.purge_is_retained(c.oid, p_retained)
    FROM pg_class c
    JOIN pg_attribute a ON a.attrelid = c.oid
    WHERE c.relnamespace IN ('public'::regnamespace, 'lodge_private'::regnamespace)
      AND c.relkind IN ('r', 'p') AND NOT c.relispartition
      AND a.attname IN ('tenant_id', 'project_id') AND a.atttypid = 'uuid'::regtype
      AND a.attnum > 0 AND NOT a.attisdropped
    GROUP BY c.oid
$fn$""",
}

_FUNCTIONS = {
    "public.lodge_tenant_row_counts(uuid, uuid[], text[])": """
CREATE OR REPLACE FUNCTION public.lodge_tenant_row_counts(
    p_tenant uuid, p_projects uuid[], p_retained text[]
) RETURNS jsonb """
    + _DEFINER
    + """ AS $fn$
DECLARE
    v_status text;
    v_claimed timestamptz;
    v_rel record;
    v_count bigint;
    v_remaining jsonb := '{}'::jsonb;
    v_retained jsonb := '{}'::jsonb;
BEGIN
    -- A purged tenant has no row; one that still has a row is counted only
    -- while a purge holds it.
    SELECT status, purge_claimed_at INTO v_status, v_claimed
    FROM public.tenants WHERE id = p_tenant;
    IF FOUND AND (v_status IS DISTINCT FROM 'deleted' OR v_claimed IS NULL) THEN
        RAISE EXCEPTION 'tenant % is not being purged', p_tenant USING ERRCODE = '55000';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.projects
        WHERE id = ANY(p_projects) AND tenant_id IS DISTINCT FROM p_tenant
    ) THEN
        RAISE EXCEPTION 'a project belongs to another tenant' USING ERRCODE = '42501';
    END IF;
    FOR v_rel IN
        SELECT * FROM lodge_private.tenant_keyed_tables(p_tenant, p_projects, p_retained)
    LOOP
        EXECUTE format('SELECT count(*) FROM %s WHERE %s', v_rel.rel::regclass, v_rel.predicate)
            INTO v_count;
        CONTINUE WHEN v_count = 0;
        IF v_rel.retained THEN
            v_retained := v_retained || jsonb_build_object(v_rel.rel::regclass::text, v_count);
        ELSE
            v_remaining := v_remaining || jsonb_build_object(v_rel.rel::regclass::text, v_count);
        END IF;
    END LOOP;
    RETURN jsonb_build_object('remaining', v_remaining, 'retained', v_retained);
END
$fn$""",
    "public.lodge_purge_tenant_rows(uuid, text[])": """
CREATE OR REPLACE FUNCTION public.lodge_purge_tenant_rows(p_tenant uuid, p_retained text[])
RETURNS jsonb """
    + _DEFINER
    + """ AS $fn$
DECLARE
    v_status text;
    v_projects uuid[];
    v_caller_tenant text := current_setting('lodge.tenant_id', true);
    v_keyed jsonb := '{}'::jsonb;
    v_owned jsonb := '{}'::jsonb;
    v_rebuilt jsonb;
    v_all jsonb;
    v_rounds integer := 0;
    v_rel record;
    v_edge record;
    v_tables oid[];
    v_todo oid[];
    v_left oid[];
    v_ready oid[];
    v_leaves oid[];
    v_cut oid[] := '{}';
    v_cut_before integer;
    v_table oid;
    v_rows bigint;
    v_inserted jsonb;
    v_pass integer := 0;
    v_tenant_gone boolean := false;
    v_deleted jsonb := '{}'::jsonb;
    v_claimed timestamptz;
BEGIN
    SELECT status, purge_claimed_at INTO v_status, v_claimed
    FROM public.tenants WHERE id = p_tenant FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'tenant % not found', p_tenant USING ERRCODE = 'P0002';
    END IF;
    IF v_status IS DISTINCT FROM 'deleted' THEN
        RAISE EXCEPTION 'tenant % is %, not deleted', p_tenant, v_status USING ERRCODE = '55000';
    END IF;
    -- Only a claimed purge (purge_organization) may delete the rows.
    IF v_claimed IS NULL THEN
        RAISE EXCEPTION 'tenant % has no purge claim', p_tenant USING ERRCODE = '55000';
    END IF;
    SELECT coalesce(array_agg(id), '{}') INTO v_projects
    FROM public.projects WHERE tenant_id = p_tenant;
    -- A table that forces row security applies its policies to the owner too;
    -- they admit the tenant's own rows.
    PERFORM set_config('lodge.tenant_id', p_tenant::text, true);

    FOR v_rel IN
        SELECT * FROM lodge_private.tenant_keyed_tables(p_tenant, v_projects, p_retained)
        WHERE NOT retained
    LOOP
        v_keyed := v_keyed || jsonb_build_object(v_rel.rel::text, v_rel.predicate);
    END LOOP;

    -- Tables with no tenant or project key whose rows depend on the tenant's:
    -- through a cascading key, or a key that cannot be NULL to a row that is
    -- itself reached only through keys. A key that cannot be NULL and refuses
    -- the delete, pointing straight at a tenant-keyed row from a table with no
    -- tenant key (a platform-wide record naming a member), is not followed:
    -- the delete then fails and names it. Repeated until both the set and
    -- every row predicate stop changing.
    LOOP
        v_rebuilt := '{}'::jsonb;
        FOR v_rel IN
            SELECT f.conrelid AS rel,
                   string_agg(
                       format(
                           '(%s) IN (SELECT %s FROM %s WHERE %s)',
                           lodge_private.purge_fk_columns(f.conrelid, f.conkey),
                           lodge_private.purge_fk_columns(f.confrelid, f.confkey),
                           f.confrelid::regclass,
                           coalesce(v_keyed ->> f.confrelid::text, v_owned ->> f.confrelid::text)
                       ),
                       ' OR ' ORDER BY f.oid
                   ) AS predicate
            FROM pg_constraint f
            JOIN pg_class c ON c.oid = f.conrelid
            WHERE f.contype = 'f' AND f.conparentid = 0 AND f.conrelid <> f.confrelid
              AND NOT v_keyed ? f.conrelid::text
              AND (v_keyed ? f.confrelid::text OR v_owned ? f.confrelid::text)
              AND c.relnamespace IN ('public'::regnamespace, 'lodge_private'::regnamespace)
              AND c.relkind IN ('r', 'p') AND NOT c.relispartition
              AND NOT lodge_private.purge_is_retained(c.oid, p_retained)
              AND (
                  f.confdeltype = 'c'
                  OR (f.confdeltype IN ('a', 'r') AND v_owned ? f.confrelid::text
                      AND NOT EXISTS (
                      SELECT 1 FROM pg_attribute a
                      WHERE a.attrelid = f.conrelid AND a.attnum = ANY(f.conkey)
                        AND NOT a.attnotnull
                  ))
              )
            GROUP BY f.conrelid
        LOOP
            v_rebuilt := v_rebuilt || jsonb_build_object(v_rel.rel::text, v_rel.predicate);
        END LOOP;
        EXIT WHEN v_rebuilt = v_owned;
        v_rounds := v_rounds + 1;
        IF v_rounds > 16 THEN
            RAISE EXCEPTION 'tables that depend on tenant rows reference each other in a cycle'
                USING ERRCODE = '55000';
        END IF;
        v_owned := v_rebuilt;
    END LOOP;
    v_all := v_keyed || v_owned;
    v_tables := ARRAY(SELECT key::oid FROM jsonb_object_keys(v_all) AS key);

    -- A nullable reference to a row about to go, from a row that stays (a
    -- deployment record naming a member, another tenant's row), is cleared.
    FOR v_edge IN
        SELECT f.conrelid, f.confrelid, f.conkey, f.confkey
        FROM pg_constraint f
        JOIN pg_class c ON c.oid = f.conrelid
        WHERE f.contype = 'f' AND f.conparentid = 0 AND f.confdeltype IN ('a', 'r')
          AND f.confrelid = ANY(v_tables) AND NOT v_owned ? f.conrelid::text
          AND NOT c.relispartition
          AND NOT lodge_private.purge_is_retained(c.oid, p_retained)
          AND NOT EXISTS (
              SELECT 1 FROM pg_attribute a
              WHERE a.attrelid = f.conrelid AND a.attnum = ANY(f.conkey) AND a.attnotnull
          )
    LOOP
        EXECUTE format(
            'UPDATE %s SET %s WHERE (%s) IN (SELECT %s FROM %s WHERE %s)%s',
            v_edge.conrelid::regclass,
            (SELECT string_agg(format('%I = NULL', a.attname), ', ')
             FROM pg_attribute a
             WHERE a.attrelid = v_edge.conrelid AND a.attnum = ANY(v_edge.conkey)),
            lodge_private.purge_fk_columns(v_edge.conrelid, v_edge.conkey),
            lodge_private.purge_fk_columns(v_edge.confrelid, v_edge.confkey),
            v_edge.confrelid::regclass,
            v_all ->> v_edge.confrelid::text,
            CASE WHEN v_all ? v_edge.conrelid::text
                 THEN format(' AND NOT coalesce((%s), false)', v_all ->> v_edge.conrelid::text)
                 ELSE '' END
        );
    END LOOP;

    v_todo := v_tables;
    WHILE cardinality(v_todo) > 0 LOOP
        v_pass := v_pass + 1;
        IF v_pass > 8 THEN
            RAISE EXCEPTION 'delete triggers kept adding rows for tenant %', p_tenant
                USING ERRCODE = '55000';
        END IF;
        SELECT jsonb_object_agg(t::text, lodge_private.purge_rows_inserted(t))
        INTO v_inserted FROM unnest(v_tables) AS t;
        v_left := v_todo;
        WHILE cardinality(v_left) > 0 LOOP
            -- Ready: no table still to empty references it through a key that
            -- refuses the delete.
            v_ready := ARRAY(
                SELECT t FROM unnest(v_left) AS t
                WHERE NOT EXISTS (
                    SELECT 1 FROM pg_constraint f
                    WHERE f.contype = 'f' AND f.conparentid = 0
                      AND f.confdeltype IN ('a', 'r')
                      AND f.confrelid = t AND f.conrelid <> t
                      AND f.conrelid = ANY(v_left) AND NOT f.oid = ANY(v_cut)
                )
            );
            -- Children first where possible, so rows a cascade would remove
            -- are deleted, and counted, under their own table.
            v_leaves := ARRAY(
                SELECT t FROM unnest(v_ready) AS t
                WHERE NOT EXISTS (
                    SELECT 1 FROM pg_constraint f
                    WHERE f.contype = 'f' AND f.conparentid = 0
                      AND f.confrelid = t AND f.conrelid <> t
                      AND f.conrelid = ANY(v_left) AND NOT f.oid = ANY(v_cut)
                )
            );
            IF cardinality(v_leaves) > 0 THEN
                v_ready := v_leaves;
            END IF;
            IF cardinality(v_ready) = 0 THEN
                v_cut_before := cardinality(v_cut);
                FOR v_edge IN
                    SELECT f.oid, f.conrelid, f.conkey
                    FROM pg_constraint f
                    WHERE f.contype = 'f' AND f.conparentid = 0
                      AND f.confdeltype IN ('a', 'r')
                      AND f.confrelid = ANY(v_left) AND f.conrelid = ANY(v_left)
                      AND f.conrelid <> f.confrelid AND NOT f.oid = ANY(v_cut)
                      AND NOT EXISTS (
                          SELECT 1 FROM pg_attribute a
                          WHERE a.attrelid = f.conrelid AND a.attnum = ANY(f.conkey)
                            AND a.attnotnull
                      )
                LOOP
                    EXECUTE format(
                        'UPDATE %s SET %s WHERE %s',
                        v_edge.conrelid::regclass,
                        (SELECT string_agg(format('%I = NULL', a.attname), ', ')
                         FROM pg_attribute a
                         WHERE a.attrelid = v_edge.conrelid AND a.attnum = ANY(v_edge.conkey)),
                        v_all ->> v_edge.conrelid::text
                    );
                    v_cut := v_cut || v_edge.oid;
                END LOOP;
                IF cardinality(v_cut) = v_cut_before THEN
                    RAISE EXCEPTION 'required foreign keys form a cycle among %',
                        (SELECT string_agg(t::regclass::text, ', ') FROM unnest(v_left) AS t)
                        USING ERRCODE = '55000';
                END IF;
                CONTINUE;
            END IF;
            FOREACH v_table IN ARRAY v_ready LOOP
                EXECUTE format(
                    'DELETE FROM %s WHERE %s', v_table::regclass, v_all ->> v_table::text
                );
                GET DIAGNOSTICS v_rows = ROW_COUNT;
                IF v_rows > 0 THEN
                    v_deleted := v_deleted || jsonb_build_object(
                        v_table::regclass::text,
                        coalesce((v_deleted ->> v_table::regclass::text)::bigint, 0) + v_rows
                    );
                END IF;
            END LOOP;
            v_left := ARRAY(SELECT t FROM unnest(v_left) AS t WHERE NOT t = ANY(v_ready));
        END LOOP;
        -- The tenant row goes last, inside the walk: its own delete triggers
        -- queue rows that the next pass removes.
        IF NOT v_tenant_gone THEN
            DELETE FROM public.tenants WHERE id = p_tenant;
            v_tenant_gone := true;
        END IF;
        -- Delete triggers queue work (offboarding, access recomputation) in
        -- other tables; any that received rows during this pass is walked again.
        v_todo := ARRAY(
            SELECT t FROM unnest(v_tables) AS t
            WHERE lodge_private.purge_rows_inserted(t) > (v_inserted ->> t::text)::bigint
        );
    END LOOP;
    PERFORM set_config('lodge.tenant_id', coalesce(v_caller_tenant, ''), true);
    RETURN jsonb_build_object('deleted', v_deleted, 'projects', to_jsonb(v_projects));
END
$fn$""",
}


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS purge_requested_at timestamptz, "
            "ADD COLUMN IF NOT EXISTS purge_claimed_at timestamptz"
        ],
    )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tenants_purge_requested ON tenants (purge_requested_at) "
        "WHERE purge_requested_at IS NOT NULL"
    )
    for signature, definition in {**_HELPERS, **_FUNCTIONS}.items():
        op.execute(definition)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    # The runtime role receives EXECUTE on the two public functions through the
    # default privileges role provisioning sets (backend.core.db.app_role); the
    # helpers stay in lodge_private, where it has none.


def downgrade() -> None:
    for signature in [*_FUNCTIONS, *_HELPERS]:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP INDEX IF EXISTS ix_tenants_purge_requested")
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE tenants DROP COLUMN IF EXISTS purge_claimed_at, "
            "DROP COLUMN IF EXISTS purge_requested_at"
        ],
    )
