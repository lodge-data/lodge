"""0888 removes the refresh barrier from every table that carries it.

0693 put the barrier on each pgvector collection table that existed when it
ran, so production carries it on tables that a fresh database never creates.
0888 must drop it there too (otherwise ``DROP FUNCTION
lodge_pending_access_projects()`` fails on the policy that still depends on
it), and its downgrade must restore it there.
"""

from alembic import command
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.tests.support.historical_access import database_at_revision, migration_config

_COLLECTION = "claude_barrier_vectors"
_BARRIERED = (
    "SELECT polrelid::regclass::text FROM pg_policy WHERE polname = 'lodge_access_refresh_barrier'"
)


def _barriered(owner_engine: Engine) -> list[str]:
    with owner_engine.connect() as connection:
        return sorted(connection.execute(text(_BARRIERED)).scalars())


def _add_barriered_collection(owner_engine: Engine) -> None:
    with owner_engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        connection.execute(
            text(
                f"CREATE TABLE public.{_COLLECTION} "
                "(id text PRIMARY KEY, content text, metadata jsonb, embedding vector(3))"
            )
        )
        connection.execute(
            text("SELECT public.lodge_secure_vector_collection(:name)"), {"name": _COLLECTION}
        )
        connection.execute(
            text(
                f"CREATE POLICY lodge_access_refresh_barrier ON public.{_COLLECTION} "
                "AS RESTRICTIVE FOR SELECT USING "
                "(project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())))"
            )
        )


def test_the_barrier_leaves_and_returns_on_vector_collections(database_url: str) -> None:
    with database_at_revision(database_url, "0887_audit_log_chain_guard") as owner_engine:
        config = migration_config(owner_engine)
        base = _barriered(owner_engine)
        _add_barriered_collection(owner_engine)
        assert _barriered(owner_engine) == sorted([*base, _COLLECTION])

        command.upgrade(config, "0888_access_serves_committed")
        assert _barriered(owner_engine) == []

        command.downgrade(config, "0887_audit_log_chain_guard")
        assert _barriered(owner_engine) == sorted([*base, _COLLECTION])

        command.upgrade(config, "head")
        assert _barriered(owner_engine) == []
