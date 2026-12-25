"""Committed PostgreSQL and Redis fixtures for process-isolated readers."""

from __future__ import annotations

import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlmodel import Session

from backend.config import settings
from backend.core.db.app_role import provision_app_role
from backend.core.middleware.principal_context import principal_scope
from backend.tests.support import database_fixtures as databases
from backend.tests.support.test_database import RUNTIME_ROLE


@pytest.fixture(scope="session")
def reader_database_template(database_url):
    admin_url = make_url(database_url).set(database="postgres")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    name = "lodge_reader_test_template_" + uuid.uuid4().hex
    seed_url = make_url(database_url).set(database=name)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        databases.migrate_test_database(seed_url.render_as_string(hide_password=False))
        owner = create_engine(seed_url)
        try:
            databases.create_test_tables(owner)
            databases.install_merge_triggers(owner)
            databases.seed_edge_type_registry(owner)
            databases._seed_default_test_tenant(owner)
            databases._seed_fixture_tenant_builtin_roles(owner)
            provision_app_role(owner, RUNTIME_ROLE)
        finally:
            owner.dispose()
        databases._seed_builtin_roles_for_new_tenants()
        yield admin_url, seed_url, name
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def reader_database_url(reader_database_template):
    admin_url, seed_url, template = reader_database_template
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    name = "lodge_reader_test_" + uuid.uuid4().hex
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
    try:
        yield seed_url.set(database=name)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def engine(reader_database_url, monkeypatch):
    runtime_url = reader_database_url.update_query_dict({"options": databases._RUNTIME_OPTIONS})
    monkeypatch.setattr(settings, "database_url", runtime_url.render_as_string(hide_password=False))
    monkeypatch.setattr(
        settings,
        "database_migration_url",
        reader_database_url.render_as_string(hide_password=False),
    )
    result = create_engine(runtime_url)
    try:
        yield result
    finally:
        result.dispose()


@pytest.fixture
def owner_engine(reader_database_url):
    result = create_engine(reader_database_url)
    try:
        yield result
    finally:
        result.dispose()


@pytest.fixture
def db_session(engine, owner_engine, monkeypatch):
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    databases._route_control_sessions_to_test_factory(monkeypatch)
    databases.ensure_fixture_reader(owner_engine)
    with Session(engine) as session, principal_scope(databases.FIXTURE_READER):
        yield session


@pytest.fixture
def reader_redis(monkeypatch):
    directory = tempfile.TemporaryDirectory(prefix="lodge-reader-redis-", dir="/tmp")
    socket = Path(directory.name) / "redis.sock"
    process = subprocess.Popen(
        [
            "redis-server",
            "--port",
            "0",
            "--unixsocket",
            str(socket),
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if socket.exists():
                break
            if process.poll() is not None:
                raise RuntimeError("test Redis exited during startup")
            time.sleep(0.01)
        if not socket.exists():
            raise RuntimeError("test Redis did not start")
        monkeypatch.setattr(settings, "redis_url", f"unix://{socket}")
        yield
    finally:
        process.terminate()
        process.wait(timeout=5)
        directory.cleanup()
