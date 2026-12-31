"""Connecting an app while working in an organization other than the account's home.

Requests run as the runtime database role with their own transactions, so
row-level security applies as it does in production.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthClient, OAuthGrant, OAuthRefreshToken
from backend.models.access.users import TenantMembership, User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    authorize_params,
    connect,
    make_project,
    make_user,
    no_admission_maintenance,
    pkce_pair,
    register,
    session_headers,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


@pytest.fixture
def session_factory(engine: Engine):
    return lambda: Session(engine)


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)


@pytest.fixture
def world(engine: Engine):
    """A person at home in the default tenant who also belongs to a second one."""

    suffix = uuid.uuid4().hex[:8]
    with Session(engine) as session:
        second = Tenant(name=f"Second {suffix}", slug=f"second-{suffix}")
        session.add(second)
        session.commit()
        second_id = second.id
        person = make_user(session)
        session.add(TenantMembership(user_id=person.id, tenant_id=second_id))
        session.commit()
        at_home = make_project(session, person)
        away = make_project(session, person, tenant_id=second_id)
    try:
        yield person, second_id, at_home, away
    finally:
        with Session(engine) as session:
            grants = list(session.exec(select(OAuthGrant).where(OAuthGrant.user_id == person.id)))
            clients = [grant.client_pk for grant in grants]
            session.execute(
                delete(OAuthRefreshToken).where(
                    col(OAuthRefreshToken.grant_id).in_([grant.id for grant in grants])
                )
            )
            session.execute(delete(OAuthGrant).where(col(OAuthGrant.user_id) == person.id))
            session.execute(delete(ApiKey).where(col(ApiKey.user_id) == person.id))
            session.execute(delete(Project).where(col(Project.owner_id) == person.id))
            session.execute(delete(DomainEvent).where(col(DomainEvent.actor_id) == person.id))
            session.execute(delete(User).where(col(User.id) == person.id))
            session.execute(delete(OAuthClient).where(col(OAuthClient.id).in_(clients)))
            session.execute(delete(DomainEvent).where(col(DomainEvent.tenant_id) == second_id))
            session.execute(delete(Tenant).where(col(Tenant.id) == second_id))
            session.commit()


def _refresh(client: TestClient, tokens: dict):
    return client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": tokens["client_id"],
            "refresh_token": tokens["refresh_token"],
        },
    )


def _reach(client: TestClient, token: str) -> tuple[str, set[str]]:
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    listed = client.get("/api/auth/me/projects", headers=headers)
    assert listed.status_code == 200, listed.text
    return me.json()["tenant_id"], {row["id"] for row in listed.json()}


@pytest.mark.parametrize("limited", [False, True])
def test_a_connection_acts_in_the_organization_it_was_approved_in(
    app, engine: Engine, world, limited: bool
) -> None:
    person, second_id, at_home, away = world
    with TestClient(app, raise_server_exceptions=False) as client:
        client.cookies.set(f"lodge_org_{person.id}", str(second_id))
        tokens = connect(client, person, away if limited else None)
        client.cookies.clear()
        assert _reach(client, tokens["access_token"]) == (str(second_id), {str(away.id)})

        refreshed = _refresh(client, tokens)
        assert refreshed.status_code == 200, refreshed.text
        rotated = {**refreshed.json(), "client_id": tokens["client_id"]}
        assert _reach(client, rotated["access_token"]) == (str(second_id), {str(away.id)})

        # A connection approved at home works alongside it.
        home = connect(client, person, None)
        assert _reach(client, home["access_token"]) == (str(person.tenant_id), {str(at_home.id)})
        assert _reach(client, rotated["access_token"])[0] == str(second_id)

        with Session(engine) as session:
            membership = session.exec(
                select(TenantMembership).where(
                    TenantMembership.user_id == person.id,
                    TenantMembership.tenant_id == second_id,
                )
            ).one()
            membership.is_active = False
            session.add(membership)
            session.commit()
        stopped = _refresh(client, rotated)
        assert stopped.status_code == 400 and stopped.json()["error"] == "invalid_grant"
        assert _refresh(client, home).status_code == 200


def test_switching_organizations_voids_an_open_approval(app, world) -> None:
    person, second_id, _, _ = world
    with TestClient(app, raise_server_exceptions=False) as client:
        registered = register(client)
        _, challenge = pkce_pair()
        context = client.get(
            "/api/oauth/authorize/context",
            params=authorize_params(registered["client_id"], challenge),
            headers=session_headers(person),
        ).json()
        client.cookies.set(f"lodge_org_{person.id}", str(second_id))
        refused = client.post(
            "/api/oauth/authorize/decision",
            json={"consent_token": context["consent_token"], "approve": True},
            headers=session_headers(person),
        )
    assert refused.status_code == 400
    assert "switched organizations" in refused.json()["detail"]
