"""Table read admissions share the project access fence instead of excluding each other.

``lodge_private.table_selection_admit`` took the project's access fence
(``pg_advisory_xact_lock(hashtextextended(project, 1963))``) in exclusive mode
for every admission. The fence is a transaction lock, so a reader holds it until
its transaction ends: a pipeline seal streaming a complete table held it for six
minutes, and every other read of that project, not only every access write,
queued behind it.

Readers need the fence only to keep access writers out: an admission must not
observe part of a writer's commit, and the read governor, model read fences and
pinned heads rely on nothing committing access changes until the reading
transaction ends. Shared mode keeps exactly that. A shared holder conflicts with
an exclusive holder in both directions, as two exclusive holders did, so every
access writer still waits for every open reader and every reader still waits for
an open writer. Two readers no longer exclude each other. Postgres also queues a
new shared request behind a waiting exclusive one, so writers are not starved.

Only ``read`` becomes shared. ``export``, ``write``, ``agent``, ``aggregate``
and ``embed`` admissions keep the exclusive fence: copy publication, destination
signing and derived-table publication admit with ``export`` and then write the
project's access state in the same transaction, so they must stay exclusive from
their first admission instead of upgrading a shared fence later.

Readers' own writes inside an admission are safe without mutual exclusion:
``lodge_intern_access_tuple`` takes its own vocabulary lock and inserts with
``ON CONFLICT``; ``lodge_access_note_tuple_use`` and the row-signing key insert
use ``ON CONFLICT DO NOTHING``.

The function body is patched in place, as 0746 did, so earlier patches to the
same function are kept. Code needs no change: callers see the same admission.
"""

from alembic import op

revision = "0908_shared_table_read_fence"
down_revision = "0907_public_app_read_inputs"
branch_labels = None
depends_on = None

_EXCLUSIVE = "    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));\n"
_BY_OPERATION = (
    "    IF p_operation='read' THEN\n"
    "        PERFORM pg_advisory_xact_lock_shared(hashtextextended(p_project::text,1963));\n"
    "    ELSE\n"
    "        PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));\n"
    "    END IF;\n"
)


def _replace_once(before: str, after: str) -> None:
    op.execute(
        f"""
        DO $patch$
        DECLARE definition text;
        BEGIN
            definition:=pg_get_functiondef(
                'lodge_private.table_selection_admit(uuid,uuid,text,text[])'::regprocedure);
            IF (length(definition)-length(replace(definition,$before${before}$before$,'')))
                    <> length($before${before}$before$) THEN
                RAISE EXCEPTION 'Canonical table selection admission changed';
            END IF;
            EXECUTE replace(definition,$before${before}$before$,$after${after}$after$);
        END
        $patch$;
        """
    )


def upgrade() -> None:
    _replace_once(_EXCLUSIVE, _BY_OPERATION)


def downgrade() -> None:
    _replace_once(_BY_OPERATION, _EXCLUSIVE)
