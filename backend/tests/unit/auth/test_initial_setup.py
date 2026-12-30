"""Unit tests for first-run instance setup routes and headless bootstrap."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Column, MetaData, Table
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

import backend.models  # noqa: F401 - register SQLModel tables
from backend.api.auth.dependencies import _login_attempts
from backend.api.auth_core_routes.setup import router as setup_router
from backend.api.deps import set_session_factory
from backend.core.auth import initial_setup
from backend.core.auth.initial_setup import SetupValidationError, log_setup_link, setup_code
from backend.core.auth.local import verify_password
from backend.core.auth.password_setup import PasswordPolicyError
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.sessions import AuthSession
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.scripts.ops.bootstrap_initial_admin import bootstrap_from_env

pytestmark = pytest.mark.unit

ROLES = RoleDefinition.__table__


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw) -> str:
    return "JSON"


@pytest.fixture()
def setup_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for table in (
        Tenant.__table__,
        User.__table__,
        Project.__table__,
        AuditLog.__table__,
        AuthSession.__table__,
    ):
        table.create(engine)
    # Columns only: SQLite cannot read this table's Postgres JSON default.
    columns = (Column(c.name, c.type, primary_key=c.primary_key) for c in ROLES.columns)
    Table(ROLES.name, MetaData(), *columns).create(engine)
    _login_attempts.clear()
    set_session_factory(lambda: Session(engine))
    yield engine
    _login_attempts.clear()


@pytest.fixture()
def client(setup_db):
    app = FastAPI()
    app.include_router(setup_router, prefix="/api/auth")
    return TestClient(app)


def test_setup_flow_creates_admin_sets_cookies_and_locks_permanently(
    client: TestClient, setup_db
) -> None:
    status_before = client.get("/api/auth/setup/status")
    assert status_before.status_code == 200
    assert status_before.json() == {"needs_setup": True}
    assert status_before.headers["cache-control"] == "no-store"

    resp = client.post(
        "/api/auth/setup",
        json={
            "email": "Founder@Acme.io",
            "display_name": "Jane Founder",
            "password": "correct-horse-battery",
            "organization_name": "Acme Manufacturing",
            "setup_code": setup_code(),
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "founder@acme.io"
    assert body["display_name"] == "Jane Founder"
    assert body["is_admin"] is True
    assert body["tenant_id"] is None
    assert "access_token" in resp.cookies
    assert "refresh_token" in resp.cookies

    status_after = client.get("/api/auth/setup/status")
    assert status_after.status_code == 200
    assert status_after.json() == {"needs_setup": False}

    with Session(setup_db) as session:
        user = session.exec(select(User)).one()
        tenant = session.exec(select(Tenant)).one()
        project = session.exec(select(Project)).one()
        assert user.email == "founder@acme.io"
        assert user.is_admin is True
        assert user.tenant_id is None
        assert user.hashed_password is not None
        assert verify_password("correct-horse-battery", user.hashed_password)
        assert tenant.name == "Acme Manufacturing"
        assert tenant.slug == "acme-manufacturing"
        assert project.owner_id == user.id
        assert project.tenant_id == tenant.id
        roles = session.exec(
            select(RoleDefinition.key).where(RoleDefinition.tenant_id == tenant.id)
        ).all()
        assert set(roles) == {"viewer", "editor", "admin", "tenant_admin"}

    second = client.post(
        "/api/auth/setup",
        json={
            "email": "attacker@evil.io",
            "display_name": "Attacker",
            "password": "another-valid-password",
            "setup_code": setup_code(),
        },
    )
    assert second.status_code == 403
    assert "already been completed" in second.json()["detail"]


@pytest.mark.parametrize("code", [None, "", "wrong", "é"])
def test_setup_refuses_a_request_without_the_setup_code(
    client: TestClient, setup_db, code: str | None
) -> None:
    body = {
        "email": "attacker@evil.io",
        "display_name": "Attacker",
        "password": "another-valid-password",
    }
    if code is not None:
        body["setup_code"] = code
    refused = client.post("/api/auth/setup", json=body)
    assert refused.status_code == 403
    assert "setup code" in refused.json()["detail"]
    with Session(setup_db) as session:
        assert session.exec(select(User)).all() == []


def test_setup_link_is_logged_only_while_setup_is_open(
    client: TestClient, setup_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines: list[str] = []
    monkeypatch.setattr(
        initial_setup.logger, "warning", lambda message, *args: lines.append(message % args)
    )
    monkeypatch.setattr(initial_setup.settings, "frontend_url", "")
    monkeypatch.setattr(initial_setup.settings, "port", 8123)
    with Session(setup_db) as session:
        log_setup_link(session)
    link = lines[0].split()[-1]
    assert link == f"http://127.0.0.1:8123/setup#code={setup_code()}"

    created = client.post(
        "/api/auth/setup",
        json={
            "email": "founder@acme.io",
            "display_name": "Jane Founder",
            "password": "correct-horse-battery",
            "setup_code": link.partition("#code=")[2],
        },
    )
    assert created.status_code == 201
    with Session(setup_db) as session:
        log_setup_link(session)
    assert len(lines) == 1


def test_setup_code_depends_on_the_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    before = setup_code()
    assert len(before) == 32
    assert setup_code() == before
    monkeypatch.setattr(initial_setup.settings, "secret_key", "another-key-" * 5)
    assert setup_code() != before


def test_setup_rejects_weak_password_and_invalid_email(client: TestClient) -> None:
    weak = client.post(
        "/api/auth/setup",
        json={
            "email": "admin@acme.io",
            "display_name": "Admin",
            "password": "short",
            "setup_code": setup_code(),
        },
    )
    assert weak.status_code == 400
    assert "at least 12 characters" in weak.json()["detail"]

    low_complexity = client.post(
        "/api/auth/setup",
        json={
            "email": "admin@acme.io",
            "display_name": "Admin",
            "password": "alllowercasepw",
            "setup_code": setup_code(),
        },
    )
    assert low_complexity.status_code == 400
    assert "at least three" in low_complexity.json()["detail"]

    bad_email = client.post(
        "/api/auth/setup",
        json={
            "email": "not-an-email",
            "display_name": "Admin",
            "password": "valid-password-123",
            "setup_code": setup_code(),
        },
    )
    assert bad_email.status_code == 400
    assert "valid email" in bad_email.json()["detail"]

    assert client.get("/api/auth/setup/status").json() == {"needs_setup": True}


def test_headless_bootstrap_env_behavior(setup_db, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "LODGE_INITIAL_ADMIN_EMAIL",
        "LODGE_INITIAL_ADMIN_PASSWORD",
        "LODGE_INITIAL_ADMIN_NAME",
        "LODGE_INITIAL_ORG_NAME",
    ):
        monkeypatch.delenv(key, raising=False)

    with Session(setup_db) as session:
        assert bootstrap_from_env(session) is False
        assert session.exec(select(User)).all() == []

    monkeypatch.setenv("LODGE_INITIAL_ADMIN_EMAIL", "ops@acme.io")
    with Session(setup_db) as session:
        with pytest.raises(SetupValidationError):
            bootstrap_from_env(session)

    monkeypatch.setenv("LODGE_INITIAL_ADMIN_PASSWORD", "short")
    with Session(setup_db) as session:
        with pytest.raises(PasswordPolicyError):
            bootstrap_from_env(session)

    monkeypatch.setenv("LODGE_INITIAL_ADMIN_PASSWORD", "strong-bootstrap-password")
    monkeypatch.setenv("LODGE_INITIAL_ADMIN_NAME", "Ops Admin")
    monkeypatch.setenv("LODGE_INITIAL_ORG_NAME", "Acme Ops")
    with Session(setup_db) as session:
        assert bootstrap_from_env(session) is True

    # Re-running bootstrap when users exist is an idempotent no-op.
    with Session(setup_db) as session:
        assert bootstrap_from_env(session) is False
        users = session.exec(select(User)).all()
        assert len(users) == 1
        assert users[0].email == "ops@acme.io"
        assert users[0].display_name == "Ops Admin"
