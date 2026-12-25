"""Issue a hosted-app viewer credential without waiting on the app's row lock.

``public_app_viewer_sessions.app_workspace_id`` referenced ``app_workspaces``
through a foreign key, so every credential insert took ``FOR KEY SHARE`` on the
app's row. Several writers hold ``FOR UPDATE`` on that row for a long time:
publishing (through ``lock_visible_app_workspace``), IDE saves, and every
history capture of the app (``lock_history_source_rows``), which then waits for
the project's advisory lock. History capture needs ``FOR UPDATE``: its payload
writers serialize against it with ``FOR KEY SHARE``. A workspace
snapshot of a large project can wait a long time for that project lock while
holding the app row, and every viewer who opens the app meanwhile waits for a
credential.

The credential needs no lock on the app. Each use checks that it names the app
the live publication resolves to, and it expires within minutes. So the
foreign key is dropped, and deleting an app still deletes its credentials
through an ``AFTER DELETE`` trigger. A credential inserted while its app is
being deleted can outlive the app, but no publication resolves to that app,
so nothing can use it, and it expires within minutes.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0905_viewer_session_app_unlocked"
down_revision = "0904_incremental_grant_additions"
branch_labels = None
depends_on = None

_FOREIGN_KEY = "public_app_viewer_sessions_app_workspace_id_fkey"

_DROP_FOREIGN_KEY = (
    f"ALTER TABLE public.public_app_viewer_sessions DROP CONSTRAINT IF EXISTS {_FOREIGN_KEY}"
)

_FORGET_FUNCTION = """
CREATE OR REPLACE FUNCTION lodge_private.forget_app_viewer_sessions()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public', 'pg_temp' AS $fn$
BEGIN
    DELETE FROM public.public_app_viewer_sessions WHERE app_workspace_id = OLD.id;
    RETURN OLD;
END
$fn$
"""

_FORGET_TRIGGER = """
DROP TRIGGER IF EXISTS lodge_forget_app_viewer_sessions ON public.app_workspaces;
CREATE TRIGGER lodge_forget_app_viewer_sessions
AFTER DELETE ON public.app_workspaces
FOR EACH ROW EXECUTE FUNCTION lodge_private.forget_app_viewer_sessions()
"""


def upgrade() -> None:
    op.execute(_FORGET_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION lodge_private.forget_app_viewer_sessions() FROM PUBLIC")
    # The trigger exists before the key goes, so no deletion falls between them.
    execute_with_lock_retries(op, [_FORGET_TRIGGER, _DROP_FOREIGN_KEY])


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "DELETE FROM public.public_app_viewer_sessions s WHERE NOT EXISTS "
            "(SELECT 1 FROM public.app_workspaces a WHERE a.id = s.app_workspace_id)",
            f"ALTER TABLE public.public_app_viewer_sessions ADD CONSTRAINT {_FOREIGN_KEY} "
            "FOREIGN KEY (app_workspace_id) REFERENCES public.app_workspaces(id) "
            "ON DELETE CASCADE NOT VALID",
            f"ALTER TABLE public.public_app_viewer_sessions VALIDATE CONSTRAINT {_FOREIGN_KEY}",
            "DROP TRIGGER IF EXISTS lodge_forget_app_viewer_sessions ON public.app_workspaces",
        ],
    )
    op.execute("DROP FUNCTION IF EXISTS lodge_private.forget_app_viewer_sessions()")
