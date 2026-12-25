"""Separate compatible schema preparation from runtime-dependent activation."""

from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool


def _current_revision(config: Config) -> str | None:
    url = config.get_main_option("sqlalchemy.url")
    if not url:
        raise RuntimeError("release migrations require a database URL")
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


def preparation_target(config: Config) -> str:
    script = ScriptDirectory.from_config(config)
    return _preparation_target(script, _current_revision(config))


def startup_target(config: Config) -> str | None:
    """What a starting API replica prepares, or None when a newer release already has.

    A newer release prepares the schema before its replicas take the route, so a
    replica of the serving release that restarts meanwhile finds a revision it has
    never seen. Runtime activation waits until the old generation is retired, so
    that schema still serves this release; the release tool keeps failing closed.
    """
    current = _current_revision(config)
    if current is not None and not _completed_ancestry(current):
        return None
    return _preparation_target(_release_script(), current)


def _preparation_target(script: ScriptDirectory, current: str | None) -> str:
    pending = reversed(list(script.iterate_revisions("head", current or "base")))
    for revision in pending:
        if getattr(revision.module, "requires_runtime_convergence", False):
            predecessor = revision.down_revision
            if not isinstance(predecessor, str):
                raise RuntimeError("runtime activation requires one prepared predecessor")
            return predecessor
    return "head"


@lru_cache(maxsize=1)
def _release_script() -> ScriptDirectory:
    root = Path(__file__).resolve().parent
    config = Config(str(root.parent / "alembic.ini"))
    config.set_main_option("script_location", str(root))
    return ScriptDirectory.from_config(config)


def release_head() -> str | None:
    """The newest migration packaged with this release."""
    return _release_script().get_current_head()


@lru_cache(maxsize=32)
def _completed_ancestry(current: str) -> frozenset[str]:
    script = _release_script()
    try:
        revision = script.get_revision(current)
        if revision is None or revision.revision != current:
            return frozenset()
        return frozenset(item.revision for item in script.iterate_revisions(current, "base"))
    except CommandError:
        # An unknown release must not treat an early-created function as proof
        # that its backfill or activation transaction has completed.
        return frozenset()


def revision_is_applied(session: Session, required: str) -> bool:
    """Require a completed known migration, including any known descendant release.

    Read the live revision once per check; cache only the immutable packaged
    migration graph. Missing, ambiguous and unknown revisions fail closed.
    """
    current = list(
        session.execute(text("SELECT version_num FROM public.alembic_version")).scalars()
    )
    return len(current) == 1 and required in _completed_ancestry(current[0])
