"""OAuth 2.1 authorization server for MCP clients: discovery, DCR, consent, tokens."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthGrant
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import revoke_api_key
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    REDIRECT,
    RESOURCE,
    approve,
    authorize_params,
    connect,
    exchange,
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
    pkce_pair,
    query_of,
    register,
    session_headers,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)


def _me(client: TestClient, token: str):
    return client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_discovery_documents_point_at_each_other(client: TestClient) -> None:
    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/api/mcp",
    ):
        prm = client.get(path).json()
        assert prm["resource"] == RESOURCE
        assert prm["authorization_servers"] == [ORIGIN]
        assert "merge:branches" in prm["scopes_supported"]
        assert "admin:tenants" not in prm["scopes_supported"]
        assert "read:projects" in prm["scopes_supported"]
    asm = client.get("/.well-known/oauth-authorization-server").json()
    assert asm["issuer"] == ORIGIN
    assert asm["authorization_endpoint"] == f"{ORIGIN}/api/oauth/authorize"
    assert asm["token_endpoint"] == f"{ORIGIN}/api/oauth/token"
    assert asm["registration_endpoint"] == f"{ORIGIN}/api/oauth/register"
    assert asm["revocation_endpoint"] == f"{ORIGIN}/api/oauth/revoke"
    assert asm["code_challenge_methods_supported"] == ["S256"]
    assert asm["grant_types_supported"] == ["authorization_code", "refresh_token"]


def test_cookie_free_endpoints_answer_browser_clients_from_any_origin() -> None:
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    from backend.api.oauth.cors import OAuthEndpointCorsMiddleware

    app = FastAPI()

    @app.post("/api/oauth/token")
    async def token() -> dict:
        return {}

    @app.post("/api/oauth/authorize/decision")
    async def decision() -> dict:
        return {}

    app.add_middleware(CORSMiddleware, allow_origins=[ORIGIN], allow_credentials=True)
    app.add_middleware(OAuthEndpointCorsMiddleware)
    with TestClient(app) as browser:
        preflight = browser.options(
            "/api/oauth/token",
            headers={"Origin": "http://localhost:6274", "Access-Control-Request-Method": "POST"},
        )
        assert preflight.status_code == 204
        assert preflight.headers["access-control-allow-origin"] == "*"
        posted = browser.post("/api/oauth/token", headers={"Origin": ORIGIN})
        assert posted.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in posted.headers
        consent = browser.options(
            "/api/oauth/authorize/decision",
            headers={"Origin": "https://evil.test", "Access-Control-Request-Method": "POST"},
        )
        assert consent.status_code == 400
        assert "access-control-allow-origin" not in consent.headers


def test_registration_accepts_web_and_loopback_clients_and_issues_secrets_once(
    client: TestClient,
) -> None:
    public = register(client)
    assert public["client_id"].startswith("lmc_")
    assert "client_secret" not in public
    confidential = register(
        client,
        redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
        token_endpoint_auth_method="client_secret_post",
    )
    assert confidential["client_secret"].startswith("lcs_")
    assert confidential["client_secret_expires_at"] == 0


@pytest.mark.parametrize(
    "uri",
    [
        "http://evil.example/callback",
        "javascript:alert(1)",
        "https://claude.ai/cb#frag",
        "https://user:pw@claude.ai/cb",
        "data:text/html,hi",
        "file:///etc/passwd",
        "myapp://host/cb",
        "https:///nohost",
    ],
)
def test_registration_refuses_unsafe_redirect_uris(client: TestClient, uri: str) -> None:
    response = client.post(
        "/api/oauth/register", json={"redirect_uris": [uri], "token_endpoint_auth_method": "none"}
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


def test_authorize_sends_valid_requests_to_consent_and_never_redirects_to_unknown_uris(
    client: TestClient,
) -> None:
    registered = register(client)
    _, challenge = pkce_pair()
    params = authorize_params(registered["client_id"], challenge)
    ok = client.get("/api/oauth/authorize", params=params, follow_redirects=False)
    assert ok.status_code == 302
    assert ok.headers["location"].startswith("/oauth/authorize?")

    foreign = client.get(
        "/api/oauth/authorize",
        params={**params, "redirect_uri": "https://evil.example/cb"},
        follow_redirects=False,
    )
    assert foreign.status_code == 400 and "location" not in foreign.headers

    no_pkce = client.get(
        "/api/oauth/authorize",
        params={**params, "code_challenge_method": "plain"},
        follow_redirects=False,
    )
    assert no_pkce.status_code == 302
    error = query_of(no_pkce.headers["location"])
    assert no_pkce.headers["location"].startswith(REDIRECT)
    assert error["error"] == "invalid_request" and error["state"] == "st-123"

    escalate = client.get(
        "/api/oauth/authorize",
        params={**params, "scope": "read:projects admin:tenants"},
        follow_redirects=False,
    )
    assert query_of(escalate.headers["location"])["error"] == "invalid_scope"


def test_consent_requires_a_signed_in_person_not_an_api_key(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    make_project(db_session, person)
    registered = register(client)
    _, challenge = pkce_pair()
    params = authorize_params(registered["client_id"], challenge)
    key = issue_key(db_session, person, ["read:projects"])
    refused = client.get(
        "/api/oauth/authorize/context", params=params, headers={"Authorization": f"Bearer {key}"}
    )
    assert refused.status_code == 403
    anonymous = client.get("/api/oauth/authorize/context", params=params)
    assert anonymous.status_code == 401


def test_consent_token_is_bound_to_the_person_and_cannot_be_forged(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    other = make_user(db_session)
    project = make_project(db_session, person)
    registered = register(client)
    _, challenge = pkce_pair()
    params = authorize_params(registered["client_id"], challenge)
    context = client.get(
        "/api/oauth/authorize/context", params=params, headers=session_headers(person)
    ).json()
    assert [p["id"] for p in context["projects"]] == [str(project.id)]
    token = context["consent_token"]
    body = {"consent_token": token, "approve": True, "project_id": str(project.id)}

    stolen = client.post("/api/oauth/authorize/decision", json=body, headers=session_headers(other))
    assert stolen.status_code == 400
    tampered = client.post(
        "/api/oauth/authorize/decision",
        json={**body, "consent_token": token[:-2] + ("AA" if token[-2:] != "AA" else "BB")},
        headers=session_headers(person),
    )
    assert tampered.status_code == 400
    missing = client.post(
        "/api/oauth/authorize/decision",
        json={"approve": True, "project_id": str(project.id)},
        headers=session_headers(person),
    )
    assert missing.status_code == 422
    widened = client.post(
        "/api/oauth/authorize/decision",
        json={**body, "scopes": ["read:projects", "admin:tenants"]},
        headers=session_headers(person),
    )
    assert widened.status_code == 422


def test_consent_refuses_a_project_the_person_cannot_open(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    stranger = make_user(db_session)
    foreign_project = make_project(db_session, stranger)
    registered = register(client)
    _, challenge = pkce_pair()
    params = authorize_params(registered["client_id"], challenge)
    context = client.get(
        "/api/oauth/authorize/context", params=params, headers=session_headers(person)
    ).json()
    response = client.post(
        "/api/oauth/authorize/decision",
        json={
            "consent_token": context["consent_token"],
            "approve": True,
            "project_id": str(foreign_project.id),
        },
        headers=session_headers(person),
    )
    assert response.status_code == 404


def test_denied_consent_returns_access_denied_to_the_client(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    registered = register(client)
    _, challenge = pkce_pair()
    params = authorize_params(registered["client_id"], challenge)
    context = client.get(
        "/api/oauth/authorize/context", params=params, headers=session_headers(person)
    ).json()
    response = client.post(
        "/api/oauth/authorize/decision",
        json={"consent_token": context["consent_token"], "approve": False},
        headers=session_headers(person),
    )
    query = query_of(response.json()["redirect_to"])
    assert query["error"] == "access_denied" and query["state"] == "st-123"


def test_code_exchange_issues_a_project_scoped_key_with_the_approved_scopes(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project, scopes=["read:projects", "read:documents"])
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 3600
    assert tokens["scope"] == "read:projects read:documents"
    me = _me(client, tokens["access_token"]).json()
    assert me["granted_scopes"] == ["read:documents", "read:projects"]
    assert me["granted_project_ids"] == [str(project.id)]
    assert me["is_admin"] is False
    key = db_session.exec(select(ApiKey).where(ApiKey.name == "MCP: Test Agent")).first()
    assert key is not None and key.expires_at is not None and key.user_id == person.id


def test_an_app_connects_through_an_earlier_configured_address(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    earlier = "https://earlier.test"
    resource = f"{earlier}/api/mcp"
    monkeypatch.setattr(settings, "cors_origins", [ORIGIN, earlier])
    path = "/.well-known/oauth-protected-resource/api/mcp"
    host = {"Host": "earlier.test"}

    # MCP clients refuse metadata naming another origin than the URL they were given.
    challenge = client.post("/api/mcp", json={}, headers=host).headers["www-authenticate"]
    assert f'resource_metadata="{earlier}{path}"' in challenge
    metadata = client.get(path, headers=host).json()
    assert metadata["resource"] == resource
    assert metadata["authorization_servers"] == [ORIGIN]

    person = make_user(db_session)
    registered = register(client)
    verifier, code_challenge = pkce_pair()
    params = authorize_params(registered["client_id"], code_challenge, resource=resource)
    code = approve(client, person, make_project(db_session, person), params)
    other_address = exchange(client, registered["client_id"], code, verifier)
    assert other_address.json()["error"] == "invalid_target"
    tokens = exchange(client, registered["client_id"], code, verifier, resource=resource)
    assert tokens.status_code == 200, tokens.text
    assert _me(client, tokens.json()["access_token"]).status_code == 200
    refreshed = _refresh(
        client, registered["client_id"], tokens.json()["refresh_token"], resource=resource
    )
    assert refreshed.status_code == 200, refreshed.text


def test_an_unknown_host_is_never_named_as_the_resource(client: TestClient) -> None:
    path = "/.well-known/oauth-protected-resource/api/mcp"
    for host in ("evil.example", "lodge.test.evil.example", "lodge.test@evil.example", ""):
        assert client.get(path, headers={"Host": host}).json()["resource"] == RESOURCE
        challenge = client.post("/api/mcp", json={}, headers={"Host": host})
        assert f'resource_metadata="{ORIGIN}{path}"' in challenge.headers["www-authenticate"]


def test_code_exchange_enforces_pkce_redirect_uri_and_client(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    registered = register(client)
    other_client = register(client)
    verifier, challenge = pkce_pair()
    code = approve(client, person, project, authorize_params(registered["client_id"], challenge))
    wrong_verifier = exchange(client, registered["client_id"], code, pkce_pair()[0])
    assert wrong_verifier.json()["error"] == "invalid_grant"
    wrong_redirect = exchange(
        client, registered["client_id"], code, verifier, redirect_uri="http://127.0.0.1:1/cb"
    )
    assert wrong_redirect.json()["error"] == "invalid_grant"
    wrong_client = exchange(client, other_client["client_id"], code, verifier)
    assert wrong_client.json()["error"] == "invalid_grant"
    wrong_resource = exchange(
        client, registered["client_id"], code, verifier, resource="https://evil.example/mcp"
    )
    assert wrong_resource.json()["error"] == "invalid_target"
    assert exchange(client, registered["client_id"], code, verifier).status_code == 200


def test_reusing_an_authorization_code_revokes_the_connection(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    registered = register(client)
    verifier, challenge = pkce_pair()
    code = approve(client, person, project, authorize_params(registered["client_id"], challenge))
    first = exchange(client, registered["client_id"], code, verifier).json()
    replay = exchange(client, registered["client_id"], code, verifier)
    assert replay.json()["error"] == "invalid_grant"
    assert _me(client, first["access_token"]).status_code == 401


def _refresh(client: TestClient, client_id: str, refresh_token: str, **extra: str):
    return client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
            **extra,
        },
    )


def test_refresh_rotates_both_tokens_and_retires_the_old_access_key(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    first = connect(client, person, project)
    second = _refresh(client, first["client_id"], first["refresh_token"]).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert second["access_token"] != first["access_token"]
    assert _me(client, first["access_token"]).status_code == 401
    assert _me(client, second["access_token"]).status_code == 200
    narrowed = _refresh(client, first["client_id"], second["refresh_token"], scope="read:projects")
    assert narrowed.json()["scope"] == "read:projects"
    widened = _refresh(
        client, first["client_id"], narrowed.json()["refresh_token"], scope="admin:tenants"
    )
    assert widened.json()["error"] == "invalid_scope"


def test_refresh_token_reuse_revokes_the_whole_grant(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    first = connect(client, person, project)
    second = _refresh(client, first["client_id"], first["refresh_token"]).json()
    replay = _refresh(client, first["client_id"], first["refresh_token"])
    assert replay.json()["error"] == "invalid_grant"
    assert _me(client, second["access_token"]).status_code == 401
    after = _refresh(client, first["client_id"], second["refresh_token"])
    assert after.json()["error"] == "invalid_grant"
    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == person.id)).one()
    db_session.refresh(grant)
    assert grant.revoked_reason == "refresh_reused"


def test_revoking_the_key_in_lodge_ends_the_connection(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project)
    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == person.id)).one()
    revoke_api_key(db_session, key_id=grant.access_key_id, actor_id=person.id)
    db_session.commit()
    refused = _refresh(client, tokens["client_id"], tokens["refresh_token"])
    assert refused.json()["error"] == "invalid_grant"


def test_refresh_stops_when_the_person_loses_the_project(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    owner = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project)
    stored = db_session.get(Project, project.id)
    stored.owner_id = owner.id
    db_session.commit()
    refused = _refresh(client, tokens["client_id"], tokens["refresh_token"])
    assert refused.json()["error"] == "invalid_grant"


def test_revocation_endpoint_ends_the_grant_and_ignores_unknown_tokens(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project)
    unknown = client.post(
        "/api/oauth/revoke", data={"client_id": tokens["client_id"], "token": "lrt_nope"}
    )
    assert unknown.status_code == 200
    revoked = client.post(
        "/api/oauth/revoke",
        data={"client_id": tokens["client_id"], "token": tokens["refresh_token"]},
    )
    assert revoked.status_code == 200
    assert _me(client, tokens["access_token"]).status_code == 401
    after = _refresh(client, tokens["client_id"], tokens["refresh_token"])
    assert after.json()["error"] == "invalid_grant"


def test_another_client_cannot_revoke_or_refresh_a_grant(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project)
    intruder = register(client)
    client.post(
        "/api/oauth/revoke",
        data={"client_id": intruder["client_id"], "token": tokens["access_token"]},
    )
    assert _me(client, tokens["access_token"]).status_code == 200
    stolen = _refresh(client, intruder["client_id"], tokens["refresh_token"])
    assert stolen.json()["error"] == "invalid_grant"


def test_confidential_clients_must_authenticate(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    registered = register(client, token_endpoint_auth_method="client_secret_post")
    verifier, challenge = pkce_pair()
    code = approve(client, person, project, authorize_params(registered["client_id"], challenge))
    unauthenticated = exchange(client, registered["client_id"], code, verifier)
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["error"] == "invalid_client"
    wrong = exchange(client, registered["client_id"], code, verifier, client_secret="lcs_wrong")
    assert wrong.status_code == 401
    ok = exchange(
        client, registered["client_id"], code, verifier, client_secret=registered["client_secret"]
    )
    assert ok.status_code == 200, ok.text
    assert ok.headers["cache-control"] == "no-store"


def test_registration_is_capped_per_client_address(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.api.oauth import rate_limit

    monkeypatch.setattr(rate_limit, "REGISTRATIONS_PER_MINUTE", 2)
    # X-Real-IP is only believed behind the deployment's own proxy.
    monkeypatch.setattr("backend.config.settings.trust_proxy_headers", True)
    body = {"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none"}
    first_address = {"X-Real-IP": "203.0.113.7", "X-Forwarded-For": "198.51.100.1"}
    statuses = [
        client.post("/api/oauth/register", json=body, headers=first_address).status_code
        for _ in range(3)
    ]
    assert statuses == [201, 201, 429]
    spoofed = client.post(
        "/api/oauth/register",
        json=body,
        headers={**first_address, "X-Forwarded-For": "198.51.100.99"},
    )
    assert spoofed.status_code == 429
    other = client.post("/api/oauth/register", json=body, headers={"X-Real-IP": "203.0.113.8"})
    assert other.status_code == 201
    oversized = client.post(
        "/api/oauth/register",
        json={**body, "client_name": "x" * 20_000},
        headers={"X-Real-IP": "203.0.113.9"},
    )
    assert oversized.status_code == 400
