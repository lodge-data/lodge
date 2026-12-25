"""Serialize first-time creation of a vector collection table.

``lodge_ensure_vector_collection`` checked ``to_regclass`` and then ran
``CREATE TABLE``. Two workers indexing an organization's first documents at the
same time both saw no table, both created it, and the second failed with
``duplicate key value violates unique constraint "pg_type_typname_nsp_index"``.
That failed the document's vectors run, the retry drain rolled back the chunks
the same run had written, and a later run marked the document
``skipped_permanent`` for having no chunks. Securing the new table
(``lodge_secure_vector_collection``) has the same check-then-act shape.

The function now returns at once when the collection is already created,
secured and indexed, so the steady state takes no lock. Otherwise it locks
``vector_access_collections`` (written only when a collection is created) and
runs the original checks again under that lock, so the second caller finds the
committed table and does nothing. The signature, owner and grants are
unchanged.

Revision ID: 0924_vector_collection_lock
Revises: 0923_graph_exec_timestamptz
"""

from alembic import op

revision = "0924_vector_collection_lock"
down_revision = "0923_graph_exec_timestamptz"
branch_labels = None
depends_on = None

_HEADER = """
CREATE OR REPLACE FUNCTION lodge_ensure_vector_collection(
    p_name text, p_dimension integer, p_index_max_dimension integer
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    index_name text := 'idx_' || p_name || '_embedding';
BEGIN
    IF p_name !~ '^[a-z_][a-z0-9_]{0,48}$' OR p_dimension IS NULL OR p_dimension <= 0 THEN
        RAISE EXCEPTION 'invalid vector collection definition' USING ERRCODE = '22023';
    END IF;
"""

_EXTENSION = """
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        RAISE EXCEPTION 'the vector extension is not installed' USING ERRCODE = '0A000';
    END IF;
"""

_LOCK = """
    IF to_regclass(format('public.%I', p_name)) IS NOT NULL
       AND EXISTS (SELECT 1 FROM public.vector_access_collections WHERE table_name = p_name)
       AND (p_dimension > p_index_max_dimension
            OR to_regclass(format('public.%I', index_name)) IS NOT NULL) THEN
        RETURN;
    END IF;
    -- Self-conflicting (readers are not blocked) and held until the caller's
    -- transaction ends, so a concurrent caller waits for the creating one to
    -- commit. A relation lock, not an advisory lock: acquiring one applies the
    -- catalog invalidations that commit sent, without which the waiter's
    -- to_regclass would still report the table missing.
    LOCK TABLE public.vector_access_collections IN SHARE ROW EXCLUSIVE MODE;
"""

_BODY = """
    IF to_regclass(format('public.%I', p_name)) IS NULL THEN
        EXECUTE format(
            'CREATE TABLE public.%I (id text PRIMARY KEY, embedding vector(%s), '
            'metadata jsonb NOT NULL DEFAULT ''{}''::jsonb, content text NOT NULL DEFAULT '''')',
            p_name, p_dimension
        );
    END IF;
    PERFORM public.lodge_secure_vector_collection(p_name);
    IF p_dimension <= p_index_max_dimension
       AND to_regclass(format('public.%I', index_name)) IS NULL THEN
        EXECUTE format('CREATE INDEX %I ON public.%I '
                       'USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)',
                       index_name, p_name);
    END IF;
END
$fn$;
"""


def upgrade() -> None:
    # A collection that is already set up needs no extension check either.
    op.execute(_HEADER + _LOCK + _EXTENSION + _BODY)


def downgrade() -> None:
    # The 0681 definition: the same checks without the lock.
    op.execute(_HEADER + _EXTENSION + _BODY)
