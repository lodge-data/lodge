"""OAuth rotation keeps real request authority while retaining legacy row scopes."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, or_, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.request_identity import verified_http_caller
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.security.tokens import hash_token
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthClient, OAuthGrant, OAuthRefreshToken
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.tests.api.access.oauth_mcp_support import ORIGIN, connect, make_project, make_user
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


@pytest.fixture
def session_factory(engine: Engine):
    # Requests own independent transactions, never an owner/savepoint test session.
    return lambda: Session(engine)


@pytest.fixture(autouse=True)
def public_origin(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)


@pytest.fixture
def world(engine: Engine, shape):
    with Session(engine) as session:
        role = session.execute(
            text(
                "SELECT current_user,r.rolsuper,r.rolbypassrls,"
                "c.relowner=current_user::regrole FROM pg_roles r CROSS JOIN pg_class c "
                "WHERE r.rolname=current_user AND c.oid='api_keys'::regclass"
            )
        ).one()
        assert tuple(role) == ("lodge_app", False, False, False)
        tenant_member = shape in {"tenant-wide", "project-member"}
        user = make_user(
            session,
            tenant_id=DEFAULT_TEST_TENANT_ID if tenant_member else None,
            is_admin=not tenant_member,
        )
        project = make_project(session, user)
    try:
        yield user, project, list(role)
    finally:
        with Session(engine) as session:
            grants = list(session.exec(select(OAuthGrant).where(OAuthGrant.user_id == user.id)))
            grant_ids = [grant.id for grant in grants]
            clients = [grant.client_pk for grant in grants]
            session.execute(
                delete(OAuthRefreshToken).where(OAuthRefreshToken.grant_id.in_(grant_ids))
            )
            session.execute(delete(OAuthGrant).where(OAuthGrant.user_id == user.id))
            session.execute(delete(ApiKey).where(ApiKey.user_id == user.id))
            session.execute(delete(Project).where(Project.id == project.id))
            session.execute(
                delete(DomainEvent).where(
                    or_(
                        DomainEvent.actor_id == user.id,
                        DomainEvent.payload["principal_id"].astext == str(user.id),
                    )
                )
            )
            session.execute(delete(User).where(User.id == user.id))
            session.execute(delete(OAuthClient).where(OAuthClient.id.in_(clients)))
            session.commit()


@pytest.fixture
def foreign_project(engine):
    with Session(engine) as session:
        owner = make_user(session)
        project = make_project(session, owner)
    try:
        yield project
    finally:
        with Session(engine) as session:
            session.execute(delete(Project).where(Project.id == project.id))
            session.execute(delete(User).where(User.id == owner.id))
            session.commit()


def _refresh(client, client_id, token):
    return client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": token,
        },
    )


def _snapshot():
    return {
        "tenant_unbound": get_tenant_id() is None,
        "principal_absent": get_access_principal() is None,
        "http_snapshot_absent": verified_http_caller() is None,
    }


@pytest.mark.parametrize(
    "shape",
    ["project-current", "project-member", "key-null", "key-null-header", "all-null", "tenant-wide"],
)
@pytest.mark.parametrize("terminal", ["replay", "revoke-original"])
def test_runtime_refresh_rotates_twice_and_revokes_without_retagging_history(
    app, engine: Engine, world, shape, terminal, tmp_path
):
    user, project, role = world
    wide = shape == "tenant-wide"
    trace = {"role": role, "shape": shape, "updates": [], "commits": []}

    def capture(connection, cursor, statement, parameters, context, many):
        if statement.startswith("UPDATE api_keys") and "successor_id" in statement:
            tenant = connection.exec_driver_sql(
                "SELECT current_setting('lodge.tenant_id',true)"
            ).scalar_one()
            trace["updates"].append(
                {"database_tenant_unbound": tenant == "", "rows": cursor.rowcount, **_snapshot()}
            )

    def committing(session):
        trace["commits"].append(_snapshot())

    with TestClient(app, raise_server_exceptions=False) as client:
        first = connect(client, user, None if wide else project, scopes=["read:projects"])
        with Session(engine) as session:
            grant = session.exec(select(OAuthGrant).where(OAuthGrant.user_id == user.id)).one()
            old_id = grant.access_key_id
            grant_id = grant.id
            original = session.exec(
                select(OAuthRefreshToken).where(
                    OAuthRefreshToken.token_hash == hash_token(first["refresh_token"])
                )
            ).one()
            original_id = original.id
            old = session.get(ApiKey, old_id)
            assert old.tenant_id == user.tenant_id
            if shape == "project-current":
                old.tenant_id = project.tenant_id
                session.add(old)
            if shape in {"key-null", "key-null-header", "all-null"}:
                old.tenant_id = None
                session.add(old)
            if shape == "all-null":
                grant.tenant_id = original.tenant_id = None
                session.add(grant)
                session.add(original)
            session.commit()
            original_tenants = (old.tenant_id, grant.tenant_id, original.tenant_id)
        if shape == "key-null-header":
            client.headers["X-Tenant-Id"] = str(project.tenant_id)
        event.listen(engine, "after_cursor_execute", capture)
        event.listen(Session, "before_commit", committing)
        try:
            second_response = _refresh(client, first["client_id"], first["refresh_token"])
            (tmp_path / "first-refresh-response.txt").write_text(second_response.text)
            assert second_response.status_code == 200, second_response.text
            second = second_response.json()
            third_response = _refresh(client, first["client_id"], second["refresh_token"])
            assert third_response.status_code == 200, third_response.text
            third = third_response.json()
            assert third["scope"] == second["scope"] == "read:projects"
            assert first["access_token"] != second["access_token"] != third["access_token"]
            if terminal == "replay":
                replay = _refresh(client, first["client_id"], first["refresh_token"])
                assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
            else:
                revoked = client.post(
                    "/api/oauth/revoke",
                    data={
                        "client_id": first["client_id"],
                        "token": first["refresh_token"],
                    },
                )
                assert revoked.status_code == 200, revoked.text
            denied = _refresh(client, first["client_id"], third["refresh_token"])
            assert denied.status_code == 400 and denied.json()["error"] == "invalid_grant"
        finally:
            event.remove(engine, "after_cursor_execute", capture)
            event.remove(Session, "before_commit", committing)
            (tmp_path / "runtime-scope.json").write_text(json.dumps(trace, indent=2))
        assert len(trace["updates"]) == 2
        assert all(row["rows"] == 1 for row in trace["updates"])
        assert all(row["database_tenant_unbound"] for row in trace["updates"])
        assert all(all(row[k] for k in _snapshot()) for row in trace["updates"])
        assert trace["commits"] and all(all(row.values()) for row in trace["commits"])
        with Session(engine) as session:
            old = session.get(ApiKey, old_id)
            grant = session.get(OAuthGrant, grant_id)
            original = session.get(OAuthRefreshToken, original_id)
            assert (old.tenant_id, grant.tenant_id, original.tenant_id) == original_tenants
            middle = session.get(ApiKey, old.successor_id)
            current = session.get(ApiKey, middle.successor_id)
            assert grant.access_key_id == current.id
            assert grant.revoked_at is not None and current.revoked_at is not None
            assert old.revoked_at is not None and middle.revoked_at is not None
            assert grant.revoked_reason == (
                "refresh_reused" if terminal == "replay" else "client_revoked"
            )
            for key in (middle, current):
                assert key.user_id == user.id and key.tenant_id == user.tenant_id
                assert key.scopes == ["read:projects"]
                assert key.project_ids == (None if wide else [str(project.id)])
            latest = session.exec(
                select(OAuthRefreshToken).where(
                    OAuthRefreshToken.token_hash == hash_token(third["refresh_token"])
                )
            ).one()
            assert latest.tenant_id == project.tenant_id


@pytest.mark.parametrize("shape", ["key-null"])
def test_concurrent_refresh_replay_revokes_the_single_successor(app, engine, world):
    user, project, _ = world
    with TestClient(app, raise_server_exceptions=False) as client:
        first = connect(client, user, project, scopes=["read:projects"])
        with Session(engine) as session:
            grant = session.exec(select(OAuthGrant).where(OAuthGrant.user_id == user.id)).one()
            grant_id = grant.id
            old = session.get(ApiKey, grant.access_key_id)
            old.tenant_id = None
            session.add(old)
            session.commit()
        ready = Barrier(2)

        def rotate(_):
            ready.wait(timeout=5)
            return _refresh(client, first["client_id"], first["refresh_token"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(rotate, range(2)))
        assert sorted(response.status_code for response in responses) == [200, 400]
        success = next(response for response in responses if response.status_code == 200).json()
        rejected = next(response for response in responses if response.status_code == 400)
        assert rejected.json()["error"] == "invalid_grant"
        after = _refresh(client, first["client_id"], success["refresh_token"])
        assert after.status_code == 400 and after.json()["error"] == "invalid_grant"
        with Session(engine) as session:
            grant = session.get(OAuthGrant, grant_id)
            assert grant.revoked_reason == "refresh_reused"
            keys = list(session.exec(select(ApiKey).where(ApiKey.user_id == user.id)))
            assert len(keys) == 2 and all(key.revoked_at is not None for key in keys)


@pytest.mark.parametrize("shape", ["project-current", "project-member", "tenant-wide"])
def test_rotated_access_tokens_authenticate_as_the_scoped_owner(app, world, shape, foreign_project):
    user, project, _ = world
    wide = shape == "tenant-wide"
    with TestClient(app, raise_server_exceptions=False) as client:
        tokens = connect(client, user, None if wide else project, scopes=["read:projects"])
        client_id = tokens["client_id"]
        for _ in range(3):
            response = client.get(
                "/api/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
            )
            assert response.status_code == 200, response.text
            me = response.json()
            assert me["granted_scopes"] == ["read:projects"]
            assert me["granted_project_ids"] == (None if wide else [str(project.id)])
            assert me["is_admin"] is False
            headers = {"Authorization": f"Bearer {tokens['access_token']}"}
            allowed = client.get(f"/api/projects/{project.id}/workspace", headers=headers)
            assert allowed.status_code == 200, allowed.text
            unrelated = client.get(f"/api/projects/{foreign_project.id}/workspace", headers=headers)
            assert unrelated.status_code == 404, unrelated.text
            refreshed = _refresh(client, client_id, tokens["refresh_token"])
            assert refreshed.status_code == 200, refreshed.text
            tokens = refreshed.json()
        revoked = client.post(
            "/api/oauth/revoke", data={"client_id": client_id, "token": tokens["refresh_token"]}
        )
        assert revoked.status_code == 200, revoked.text
        after = client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
        )
        assert after.status_code == 401
