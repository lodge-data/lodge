"""Run historical migration scenarios in their own disposable database.

Later migrations intentionally refuse to discard protected data. A historical
upgrade test must start at its actual predecessor, not dismantle the current
shared test database through those safety guards.
"""

from __future__ import annotations

import atexit
import inspect
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import wraps

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import column, create_engine, insert, table, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.engine import URL, Engine, make_url
from sqlmodel import Session, SQLModel

from backend.config import settings
from backend.core.db.app_role import provision_app_role
from backend.tests.support.data_access import make_access_fixture
from backend.tests.support.test_database import RUNTIME_ROLE


def insert_at_revision(session: Session, row: SQLModel) -> None:
    """Insert ``row`` with only the columns the database's current revision has.

    An ORM flush writes every column of today's model, so a scenario seeded
    before a later revision adds a column must leave that column out. Columns
    are matched by name, so a column renamed since that revision is not mapped.
    """
    mapped = type(row).__table__
    present = {
        existing["name"]
        for existing in sa_inspect(session.connection()).get_columns(
            mapped.name, schema=mapped.schema
        )
    }
    values = {
        attribute.columns[0].name: getattr(row, attribute.key)
        for attribute in sa_inspect(type(row)).column_attrs
        if attribute.columns[0].name in present
    }
    # A bare table: inserting into the mapped one adds the defaults of absent columns.
    target = table(
        mapped.name, *(column(name, mapped.c[name].type) for name in values), schema=mapped.schema
    )
    session.execute(insert(target).values(values))


def migration_config(owner_engine):
    config = Config("backend/alembic.ini")
    config.set_main_option("script_location", "backend/migrations")
    config.set_main_option(
        "sqlalchemy.url", owner_engine.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    return config


#: Migrating an empty database takes most of a minute, so each process migrates one
#: per revision and copies it for every scenario. Only the newest few are kept.
_TEMPLATES: dict[tuple[URL, str], str] = {}
_KEPT_TEMPLATES = 2


@contextmanager
def _administration(url: URL):
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            yield connection
    finally:
        admin.dispose()


def _drop_template(key: tuple[URL, str]) -> None:
    name = _TEMPLATES.pop(key)
    with _administration(key[0]) as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@atexit.register
def _drop_templates() -> None:
    for key in list(_TEMPLATES):
        _drop_template(key)


def _template_at(url: URL, revision: str) -> str:
    key = (url.set(database="postgres"), revision)
    if key in _TEMPLATES:
        return _TEMPLATES[key]
    while len(_TEMPLATES) >= _KEPT_TEMPLATES:
        _drop_template(next(iter(_TEMPLATES)))
    name = "lodge_test_template_" + uuid.uuid4().hex
    with _administration(url) as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    _TEMPLATES[key] = name
    owner = create_engine(url.set(database=name))
    try:
        with _settings_point_at(owner):
            command.upgrade(migration_config(owner), revision)
        provision_app_role(owner, RUNTIME_ROLE)
    except BaseException:
        owner.dispose()
        _drop_template(key)
        raise
    owner.dispose()
    return name


@contextmanager
def _settings_point_at(owner: Engine) -> Iterator[None]:
    """Point the application's own database settings at the disposable database."""
    url = owner.url.render_as_string(hide_password=False)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "database_migration_url", url)
        patch.setattr(settings, "database_url", url)
        yield


@contextmanager
def database_at_revision(database_url: str | URL, revision: str) -> Iterator[Engine]:
    """The owner's engine on a disposable database migrated from empty to ``revision``."""
    url = make_url(database_url)
    template = _template_at(url, revision)
    name = "lodge_test_migration_" + uuid.uuid4().hex
    owner = create_engine(url.set(database=name), connect_args={"options": "-c timezone=UTC"})
    try:
        with _administration(url) as connection:
            connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
        with _settings_point_at(owner):
            yield owner
    finally:
        owner.dispose()
        with _administration(url) as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def at_access_revision(revision: str, *, when: str | None = None):
    """Replace only this scenario's engines and fixture, preserving pytest's signature."""

    def decorate(test):
        signature = inspect.signature(test)

        @wraps(test)
        def run(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            if when is not None and not bound.arguments[when]:
                return test(*args, **kwargs)
            parent = bound.arguments["owner_engine"]
            # A legacy (tenantless) fixture parameter keeps its shape in the copy.
            original = bound.arguments.get("access_fixture")
            legacy = original is not None and original.tenant is None
            with database_at_revision(parent.url, revision) as owner:
                runtime = create_engine(
                    owner.url, connect_args={"options": f"-c role={RUNTIME_ROLE} -c timezone=UTC"}
                )
                try:
                    with owner.connect() as connection:
                        vocabulary = bool(
                            connection.scalar(text("SELECT to_regclass('access_dimensions')"))
                        )
                    fixture = make_access_fixture(owner, legacy=legacy, vocabulary=vocabulary)
                    bound.arguments["owner_engine"] = owner
                    if "engine" in bound.arguments:
                        bound.arguments["engine"] = runtime
                    bound.arguments["access_fixture"] = fixture
                    return test(*bound.args, **bound.kwargs)
                finally:
                    runtime.dispose()

        return run

    return decorate


@contextmanager
def resolvers_before_the_tenant_vocabulary(owner_engine):
    """Give a schema older than revision 0828 the resolvers current code calls.

    A historical scenario drives today's Python at an old revision. The vocabulary
    resolvers ship with revision 0828, which production applies before any release
    that calls them, so here they are installed in their pre-binding meaning (a
    dimension belongs to the project that administers it) and removed again before
    the scenario migrates forward.
    """
    names = (
        "lodge_access_local_key(text)",
        "lodge_access_dimension_in_project(uuid, uuid)",
        "lodge_access_key_in_project(uuid, uuid)",
    )
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE FUNCTION public.lodge_access_local_key(p_key text) RETURNS text "
                "LANGUAGE sql IMMUTABLE AS 'SELECT p_key'"
            )
        )
        connection.execute(
            text(
                "CREATE FUNCTION public.lodge_access_dimension_in_project(d uuid, p uuid) "
                "RETURNS boolean LANGUAGE sql STABLE AS 'SELECT EXISTS (SELECT 1 FROM "
                "public.access_dimensions WHERE id = d AND project_id = p)'"
            )
        )
        connection.execute(
            text(
                "CREATE FUNCTION public.lodge_access_key_in_project(k uuid, p uuid) "
                "RETURNS boolean LANGUAGE sql STABLE AS 'SELECT EXISTS (SELECT 1 FROM "
                "public.access_keys WHERE id = k AND project_id = p)'"
            )
        )
    try:
        yield
    finally:
        with owner_engine.begin() as connection:
            for name in names:
                connection.execute(text(f"DROP FUNCTION IF EXISTS public.{name}"))
