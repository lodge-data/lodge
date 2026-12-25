"""Shared helpers for the OAuth and MCP endpoint tests."""

from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _token_for

ORIGIN = "https://lodge.test"
RESOURCE = f"{ORIGIN}/api/mcp"
REDIRECT = "http://127.0.0.1:33418/callback"


@pytest.fixture
def no_admission_maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep request admission's background maintenance off the shared test session.

    Every API-key request starts admission's maintenance task, which wakes on a
    timer and reads settings through the control session. In this harness that
    is the one session the test and the app share, so a wake between two
    requests races the next query. Production gives each caller its own session.
    """

    from backend.modules.metering.request_admission import admission

    monkeypatch.setattr(admission, "_ensure_maintenance", lambda: None)


def _detached(session: Session, row):
    """Load ``row`` and detach it, so the test thread never lazy-loads from the
    session the app's request threads share in this harness."""

    session.refresh(row)
    session.expunge(row)
    return row


def make_user(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = DEFAULT_TEST_TENANT_ID,
    is_admin: bool = False,
) -> User:
    """A person in ``tenant_id``; ``is_admin`` with a tenant makes a tenant administrator."""

    user = User(
        id=uuid.uuid4(),
        email=f"oauth-{uuid.uuid4().hex[:8]}@test.local",
        display_name="OAuth person",
        hashed_password="x",
        is_active=True,
        is_admin=is_admin,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    return _detached(session, user)


def make_project(
    session: Session, owner: User, *, tenant_id: uuid.UUID | None = DEFAULT_TEST_TENANT_ID
) -> Project:
    project = Project(
        id=uuid.uuid4(), tenant_id=tenant_id, name=f"p-{uuid.uuid4().hex[:6]}", owner_id=owner.id
    )
    session.add(project)
    session.commit()
    return _detached(session, project)


def issue_key(
    session: Session, owner: User, scopes: list[str], project_ids: list[uuid.UUID] | None = None
) -> str:
    issued = issue_api_key(
        session,
        name=f"k-{uuid.uuid4().hex[:6]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        scopes=scopes,
        project_ids=project_ids,
    )
    session.commit()
    return issued.plaintext


def session_headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token_for(user)}"}


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge.rstrip(b"=").decode()


def register(client: TestClient, **overrides: object) -> dict:
    body = {
        "client_name": "Test Agent",
        "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        **overrides,
    }
    response = client.post("/api/oauth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def authorize_params(client_id: str, challenge: str, **overrides: str) -> dict[str, str]:
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "st-123",
        "resource": RESOURCE,
        **overrides,
    }


def query_of(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def approve(
    client: TestClient,
    user: User,
    project: Project | None,
    params: dict[str, str],
    scopes: list[str] | None = None,
) -> str:
    """Run the consent page's two calls and return the authorization code.

    ``project`` None approves the person's whole tenant (the default on the
    consent page); a project limits the connection to it (Advanced).
    """

    context = client.get(
        "/api/oauth/authorize/context", params=params, headers=session_headers(user)
    )
    assert context.status_code == 200, context.text
    decision = client.post(
        "/api/oauth/authorize/decision",
        json={
            "consent_token": context.json()["consent_token"],
            "approve": True,
            "project_id": None if project is None else str(project.id),
            "scopes": scopes,
        },
        headers=session_headers(user),
    )
    assert decision.status_code == 200, decision.text
    query = query_of(decision.json()["redirect_to"])
    assert query["state"] == params["state"]
    assert query["iss"] == ORIGIN
    return query["code"]


def exchange(client: TestClient, client_id: str, code: str, verifier: str, **extra: str):
    return client.post(
        "/api/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
            **extra,
        },
    )


def connect(
    client: TestClient, user: User, project: Project | None, scopes: list[str] | None = None
) -> dict:
    """Register, approve and exchange; returns the token response plus client_id."""

    registered = register(client)
    verifier, challenge = pkce_pair()
    code = approve(
        client, user, project, authorize_params(registered["client_id"], challenge), scopes
    )
    response = exchange(client, registered["client_id"], code, verifier)
    assert response.status_code == 200, response.text
    return {**response.json(), "client_id": registered["client_id"]}
