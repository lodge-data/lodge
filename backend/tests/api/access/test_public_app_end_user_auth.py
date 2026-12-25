"""A hosted public app can require its users to sign in with the app owner's accounts."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.modules.public_apps import signing_keys
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _entity, _publish
from backend.tests.conftest import _token_for
from backend.tests.support import public_app_tokens as idp

pytestmark = pytest.mark.integration

_UNIFORM_401 = {
    "detail": {
        "code": "sign_in_required",
        "message": "Sign in to use this app.",
        "sign_in_url": "https://app.example.com/sign-in",
        "embed_origins": ["https://app.example.com"],
    }
}


@pytest.fixture(autouse=True)
def _fresh_key_cache() -> Iterator[None]:
    signing_keys.clear_cache()
    yield
    signing_keys.clear_cache()


def _set_access(publisher: TestClient, workspace: dict, **body: Any):
    return publisher.put(f"/api/app-workspaces/{workspace['id']}/publication/access", json=body)


def _signed_in_app(publisher: TestClient, project: Project, **settings: Any) -> tuple[dict, str]:
    workspace = _app_workspace(publisher, project)
    response = _set_access(
        publisher, workspace, mode="signed_in", sign_in=idp.sign_in_settings(**settings)
    )
    assert response.status_code == 200, response.text
    return workspace, _publish(publisher, workspace, anyone_with_the_link=False)["token"]


def _bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


def _page(visitor: TestClient, link: str, headers: dict[str, str] | None = None):
    return visitor.get(
        f"/api/public-apps/{link}/ontology/entities/page",
        params={"view": "summary", "limit": 50},
        headers=headers or {},
    )


def test_a_signed_in_app_serves_a_valid_token_privately_and_refuses_none(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "Signed In Person")
    _workspace, link = _signed_in_app(publisher, project)

    missing = visitor.get(f"/api/public-apps/{link}")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == 'Bearer realm="lodge-public-app"'
    assert missing.headers["cache-control"] == "no-store"
    assert missing.json() == _UNIFORM_401

    manifest = visitor.get(f"/api/public-apps/{link}", headers=_bearer(idp.token()))
    assert manifest.status_code == 200, manifest.text
    assert manifest.headers["cache-control"] == "private, no-cache"
    assert "Authorization" in manifest.headers["vary"]
    assert manifest.json()["access"] == {
        "mode": "signed_in",
        "sign_in_url": "https://app.example.com/sign-in",
        "embed_origins": ["https://app.example.com"],
    }
    bundle = visitor.get(manifest.json()["bundle"]["url"], headers=_bearer(idp.token()))
    assert bundle.status_code == 200
    assert bundle.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert visitor.get(manifest.json()["bundle"]["url"]).status_code == 401

    page = _page(visitor, link, _bearer(idp.token()))
    assert page.status_code == 200, page.text
    assert {row["canonical_name"] for row in page.json()["items"]} == {"Signed In Person"}
    assert page.headers["cache-control"] == "private, no-cache"
    assert page.headers["vary"] == "Authorization, Accept-Encoding"
    assert _page(visitor, link).status_code == 401


def _expired() -> str:
    past = int(time.time()) - 3600
    return idp.token(iat=past - 600, exp=past)


@pytest.mark.parametrize(
    "make_token",
    [
        pytest.param(_expired, id="expired"),
        pytest.param(lambda: idp.token(nbf=int(time.time()) + 3600), id="not-yet-valid"),
        pytest.param(lambda: idp.token(iat=int(time.time()) + 3600), id="issued-in-future"),
        pytest.param(lambda: idp.token(iss="https://idp.example.com"), id="issuer-not-exact"),
        pytest.param(lambda: idp.token(iss="https://evil.example.com/"), id="wrong-issuer"),
        pytest.param(lambda: idp.token(aud="another-app"), id="wrong-audience"),
        pytest.param(lambda: idp.token(idp.rsa_key("attacker")), id="bad-signature"),
        pytest.param(lambda: idp.token(sub=None), id="missing-sub"),
        pytest.param(lambda: idp.token(sub="  "), id="blank-sub"),
        pytest.param(lambda: idp.token(exp=None), id="missing-exp"),
        pytest.param(
            lambda: idp.raw_token({"alg": "none", "kid": "k1"}, idp.claims(), None),
            id="alg-none-unsigned",
        ),
        pytest.param(
            lambda: idp.raw_token({"alg": "none", "kid": "k1"}, idp.claims(), b"x"),
            id="alg-none-signed",
        ),
        pytest.param(
            lambda: idp.raw_token(
                {"alg": "HS256", "kid": "k1"},
                idp.claims(),
                idp.public_pem(idp.rsa_key("primary")),
            ),
            id="hs256-public-key-as-secret",
        ),
        pytest.param(lambda: idp.token(padding="x" * 9000), id="oversized"),
        pytest.param(lambda: idp.token(kid="unknown-kid"), id="unknown-kid"),
        pytest.param(lambda: idp.token(headers={"crit": ["b64"]}), id="critical-header"),
        pytest.param(lambda: "not-a-jwt", id="garbage"),
        pytest.param(lambda: "exk_" + "0" * 48, id="lodge-api-key"),
    ],
)
def test_every_invalid_token_gets_the_same_401(
    publisher: TestClient, visitor: TestClient, project: Project, make_token: Any
) -> None:
    _workspace, link = _signed_in_app(publisher, project)

    response = _page(visitor, link, _bearer(make_token()))

    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == (
        'Bearer realm="lodge-public-app", error="invalid_token"'
    )
    assert response.json() == _UNIFORM_401


def test_a_lodge_session_is_never_a_credential_on_public_routes(
    publisher: TestClient, visitor: TestClient, project: Project, admin_user: User
) -> None:
    _workspace, link = _signed_in_app(publisher, project)
    lodge_session = _token_for(admin_user)

    assert _page(visitor, link, _bearer(lodge_session)).status_code == 401


def test_an_unusable_link_is_a_404_whatever_token_comes_with_it(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace, link = _signed_in_app(publisher, project)
    valid = _bearer(idp.token())
    assert visitor.get(f"/api/public-apps/exapp_{'0' * 48}", headers=valid).status_code == 404
    assert _page(visitor, f"exapp_{'1' * 48}", valid).status_code == 404

    assert publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication").status_code == 204
    revoked = _page(visitor, link, valid)
    assert revoked.status_code == 404 and revoked.json() == {"detail": "Not found"}


def test_every_signed_in_user_shares_one_read_and_one_validator(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "Shared Person")
    _workspace, link = _signed_in_app(publisher, project)
    ada = _bearer(idp.token(sub="ada", email="ada@example.com"))
    grace = _bearer(idp.token(sub="grace", email="grace@example.com"))

    first = _page(visitor, link, ada)
    second = _page(visitor, link, grace)
    revalidated = _page(visitor, link, {**grace, "If-None-Match": first.headers["etag"]})

    assert first.status_code == second.status_code == 200
    assert first.headers["etag"] == second.headers["etag"]
    assert first.content == second.content
    assert revalidated.status_code == 304


def test_the_viewer_sees_only_the_allowed_claims(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    _workspace, link = _signed_in_app(publisher, project, claims=["email"])

    viewer = visitor.get(f"/api/public-apps/{link}/viewer", headers=_bearer(idp.token(sub="ada")))

    assert viewer.status_code == 200
    body = viewer.json()
    assert (body["signed_in"], body["subject"]) == (True, "ada")
    assert body["claims"] == {"email": "ada@example.com"}
    # The viewer is a guest of the tenant: identified, holding no keys, linked to nothing.
    assert body["guest"]["display_name"] == "Ada"
    assert body["guest"]["method"] == "identity_provider"
    assert (body["keys"], body["linked_record"], body["tiles"]) == ([], None, {})
    assert viewer.headers["cache-control"] == "private, no-store"


def test_an_anyone_with_the_link_app_needs_no_token_and_refuses_an_invalid_one(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    link = _publish(publisher, _app_workspace(publisher, project))["token"]

    # Signing in is optional here, but a token that is presented must be this app's own.
    for token in ("garbage", idp.token()):
        refused = visitor.get(f"/api/public-apps/{link}", headers=_bearer(token))
        assert refused.status_code == 401
        assert 'error="invalid_token"' in refused.headers["www-authenticate"]

    manifest = visitor.get(f"/api/public-apps/{link}")
    page = _page(visitor, link)
    viewer = visitor.get(f"/api/public-apps/{link}/viewer")

    assert manifest.status_code == 200
    assert manifest.headers["cache-control"] == "public, no-cache"
    assert manifest.json()["access"] == {"mode": "link", "sign_in_url": None, "embed_origins": []}
    assert page.status_code == 200
    assert page.headers["cache-control"].startswith("public, max-age=")
    assert page.headers["vary"] == "Authorization, Accept-Encoding"
    body = viewer.json()
    assert (body["signed_in"], body["subject"], body["claims"]) == (False, None, {})
    assert (body["guest"], body["keys"], body["linked_record"]) == (None, [], None)


def test_signed_in_users_are_admitted_in_a_lane_per_subject(
    publisher: TestClient, visitor: TestClient, project: Project, monkeypatch
) -> None:
    from backend.modules.metering import request_admission

    _workspace, link = _signed_in_app(publisher, project)
    taken: list[str] = []
    acquire = request_admission.admission.leases.acquire

    async def recording(scope: str, limit: int):
        taken.append(scope)
        return await acquire(scope, limit)

    monkeypatch.setattr(request_admission.admission.leases, "acquire", recording)
    headers = {"X-Lodge-Visitor": "visitor-0123456789abcdef"}
    for subject in ("ada", "ada", "grace"):
        response = _page(visitor, link, {**headers, **_bearer(idp.token(sub=subject))})
        assert response.status_code == 200

    visitor_lanes = [scope for scope in taken if scope.startswith("pubv:")]
    assert len(visitor_lanes) == 3
    assert visitor_lanes[0] == visitor_lanes[1] != visitor_lanes[2]
    assert all("ada" not in lane and "visitor-0123" not in lane for lane in visitor_lanes)


def test_a_rotated_key_is_fetched_once_and_unknown_kids_are_rate_limited(
    publisher: TestClient, visitor: TestClient, project: Project, monkeypatch
) -> None:
    old = idp.public_jwk(idp.rsa_key("primary"), "k1", "RS256")
    new = idp.public_jwk(idp.rsa_key("rotated"), "k2", "RS256")
    served = [idp.jwks(old)]
    fetches: list[str] = []

    def fake_fetch(url: str) -> tuple[Any, float]:
        fetches.append(url)
        return served[-1], 600.0

    monkeypatch.setattr(signing_keys, "fetch_json", fake_fetch)
    clock = [1000.0]
    monkeypatch.setattr(signing_keys, "_monotonic", lambda: clock[0])
    _workspace, link = _signed_in_app(
        publisher,
        project,
        key_source="jwks_url",
        jwks=None,
        jwks_url="https://idp.example.com/.well-known/jwks.json",
    )
    assert _page(visitor, link, _bearer(idp.token())).status_code == 200
    assert len(fetches) == 1

    served.append(idp.jwks(old, new))
    clock[0] += signing_keys.REFETCH_INTERVAL_SECONDS + 1
    rotated = idp.token(idp.rsa_key("rotated"), kid="k2")
    assert _page(visitor, link, _bearer(rotated)).status_code == 200
    assert len(fetches) == 2

    # Inside the interval, unknown kids cost nothing.
    for kid in ("bogus-1", "bogus-2", "bogus-3"):
        assert _page(visitor, link, _bearer(idp.token(kid=kid))).status_code == 401
    assert len(fetches) == 2

    # After it, one unknown kid may refetch once; the next waits out a new interval.
    clock[0] += signing_keys.REFETCH_INTERVAL_SECONDS + 1
    for kid in ("bogus-4", "bogus-5"):
        assert _page(visitor, link, _bearer(idp.token(kid=kid))).status_code == 401
    assert len(fetches) == 3
    assert _page(visitor, link, _bearer(rotated)).status_code == 200


def test_a_key_set_on_a_private_address_is_never_fetched(
    publisher: TestClient, visitor: TestClient, project: Project, monkeypatch
) -> None:
    import lodge_egress
    from lodge_egress import _guard

    lodge_egress.clear_resolution_cache()
    monkeypatch.setattr(_guard, "resolve_addresses", lambda host: ["10.0.0.7"])
    _workspace, link = _signed_in_app(
        publisher,
        project,
        key_source="jwks_url",
        jwks=None,
        jwks_url="https://keys.internal.example.com/jwks.json",
    )

    assert _page(visitor, link, _bearer(idp.token())).status_code == 401
    with pytest.raises(signing_keys.SigningKeysUnavailable, match="will not fetch"):
        signing_keys.fetch_json("https://keys.internal.example.com/jwks.json")
    lodge_egress.clear_resolution_cache()


_SECRET = "s3cr3t-" + "k" * 40


def test_a_shared_secret_verifies_hs256_only_in_shared_secret_mode(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    workspace = _app_workspace(publisher, project)
    saved = _set_access(
        publisher,
        workspace,
        mode="signed_in",
        sign_in=idp.sign_in_settings(
            key_source="shared_secret", jwks=None, shared_secret=_SECRET, algorithms=["HS256"]
        ),
    )
    assert saved.status_code == 200, saved.text
    link = _publish(publisher, workspace, anyone_with_the_link=False)["token"]
    hs_token = idp.token(_SECRET, alg="HS256")

    assert _page(visitor, link, _bearer(hs_token)).status_code == 200
    assert _page(visitor, link, _bearer(idp.token())).status_code == 401

    # Saved again without the secret, the stored one is kept.
    kept = _set_access(
        publisher,
        workspace,
        mode="signed_in",
        sign_in=idp.sign_in_settings(key_source="shared_secret", jwks=None, algorithms=["HS256"]),
    )
    assert kept.status_code == 200
    assert kept.json()["sign_in"]["shared_secret_set"] is True
    assert _page(visitor, link, _bearer(hs_token)).status_code == 200

    # An asymmetric policy refuses every HMAC token, and no policy may name one.
    assert (
        _set_access(
            publisher, workspace, mode="signed_in", sign_in=idp.sign_in_settings()
        ).status_code
        == 200
    )
    assert _page(visitor, link, _bearer(hs_token)).status_code == 401
    mixed = _set_access(
        publisher,
        workspace,
        mode="signed_in",
        sign_in=idp.sign_in_settings(algorithms=["RS256", "HS256"]),
    )
    assert mixed.status_code == 422

    state = publisher.get(f"/api/app-workspaces/{workspace['id']}/publication/access")
    audits = db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "public_app.access_changed")
    ).all()
    assert audits and [a.details["shared_secret"] for a in audits][:2] == ["set", "kept"]
    for text in (saved.text, kept.text, state.text, caplog.text, *(str(a.details) for a in audits)):
        assert _SECRET not in text


def test_access_changes_are_publisher_only_and_audited(
    publisher: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    workspace = _app_workspace(publisher, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()
    editor = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    url = f"/api/app-workspaces/{workspace['id']}/publication/access"
    body = {"mode": "signed_in", "sign_in": idp.sign_in_settings()}

    assert publisher.put(url, json=body, headers=editor).status_code == 403
    assert publisher.get(url, headers=editor).status_code == 404
    assert publisher.post(f"{url}/test", json={}, headers=editor).status_code == 403
    changed = publisher.put(url, json=body)

    assert changed.status_code == 200
    event = db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "public_app.access_changed")
    ).one()
    assert event.target_id == workspace["id"]
    # An app nobody configured was open to its organization, the hosted default.
    assert event.details["mode"] == "signed_in"
    assert event.details["previous_mode"] == "organization"
    assert event.details["issuer"] == idp.ISSUER and event.details["jwks_key_ids"] == ["k1"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"algorithms": ["none"]},
        {"algorithms": ["HS256"]},
        {"clock_skew_seconds": 121},
        {"sign_in_url": "http://app.example.com/sign-in"},
        {"embed_origins": ["https://*.example.com"]},
        {"embed_origins": ["https://app.example.com/path"]},
        {"jwks_url": "https://idp.example.com/jwks"},
        {"jwks": {"keys": [{**idp.public_jwk(idp.rsa_key("primary"), "k1", "RS256"), "d": "x"}]}},
        {"jwks": {"keys": [{"kty": "oct", "k": "c2VjcmV0"}]}},
        {"audiences": []},
        {"claims": ["bad claim"]},
    ],
)
def test_unsafe_access_settings_are_refused(
    publisher: TestClient, project: Project, overrides: dict[str, Any]
) -> None:
    workspace = _app_workspace(publisher, project)

    response = _set_access(
        publisher, workspace, mode="signed_in", sign_in=idp.sign_in_settings(**overrides)
    )

    assert response.status_code == 422, response.text


def test_the_hosted_page_may_be_framed_by_the_apps_embed_origins_only(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    _workspace, link = _signed_in_app(publisher, project)
    url = "/api/public-apps/frame-ancestors"

    framed = visitor.get(url, headers={"X-Original-URI": f"/a/{link}?x=1"})
    unknown = visitor.get(url, headers={"X-Original-URI": f"/a/exapp_{'0' * 48}"})
    absent = visitor.get(url)

    assert framed.status_code == 204
    assert framed.headers["x-lodge-frame-ancestors"] == "https://app.example.com"
    assert unknown.status_code == absent.status_code == 204
    assert unknown.headers["x-lodge-frame-ancestors"] == ""
    assert absent.headers["x-lodge-frame-ancestors"] == ""


def test_the_configuration_test_reports_derived_settings_and_key_ids(
    publisher: TestClient, project: Project, monkeypatch
) -> None:
    workspace = _app_workspace(publisher, project)
    key = idp.public_jwk(idp.ec_key("supabase"), "sb1", "ES256")
    monkeypatch.setattr(signing_keys, "fetch_json", lambda url: (idp.jwks(key), 600.0))
    url = f"/api/app-workspaces/{workspace['id']}/publication/access/test"

    supabase = publisher.post(
        url, json={"provider": "supabase", "provider_input": {"project_url": idp.SUPABASE_URL}}
    ).json()
    secret_missing = publisher.post(url, json={"key_source": "shared_secret"}).json()

    assert supabase["ok"] is True
    assert supabase["derived"]["issuer"] == idp.SUPABASE_ISSUER
    assert supabase["derived"]["jwks_url"] == idp.SUPABASE_ISSUER + "/.well-known/jwks.json"
    assert supabase["derived"]["audiences"] == ["authenticated"]
    assert supabase["keys"] == [{"kid": "sb1", "kty": "EC", "alg": "ES256"}]
    assert secret_missing == {
        "ok": False,
        "derived": {
            "issuer": None,
            "jwks_url": None,
            "audiences": [],
            "algorithms": ["RS256"],
            "claims": ["sub", "email", "name"],
        },
        "keys": [],
        "error": "Enter the shared secret.",
    }


def test_openid_discovery_must_name_the_configured_issuer(
    publisher: TestClient, project: Project, monkeypatch
) -> None:
    workspace = _app_workspace(publisher, project)
    issuer = "https://login.example.com/realms/app"
    documents = {
        issuer + "/.well-known/openid-configuration": {
            "issuer": issuer + "/",
            "jwks_uri": "https://login.example.com/keys",
        }
    }
    monkeypatch.setattr(signing_keys, "fetch_json", lambda url: (documents[url], 600.0))
    url = f"/api/app-workspaces/{workspace['id']}/publication/access/test"
    body = {"provider": "oidc", "provider_input": {"issuer": issuer}}

    mismatch = publisher.post(url, json=body).json()
    documents[issuer + "/.well-known/openid-configuration"]["issuer"] = issuer
    documents["https://login.example.com/keys"] = idp.jwks(
        idp.public_jwk(idp.rsa_key("primary"), "k1", "RS256")
    )
    discovered = publisher.post(url, json=body).json()

    assert mismatch["ok"] is False and "different issuer" in mismatch["error"]
    assert discovered["ok"] is True
    assert discovered["derived"]["jwks_url"] == "https://login.example.com/keys"
    assert discovered["keys"][0]["kid"] == "k1"


def test_anyone_unknown_cannot_read_the_access_settings(
    publisher: TestClient, project: Project
) -> None:
    missing = publisher.get(f"/api/app-workspaces/{uuid.uuid4()}/publication/access")
    assert missing.status_code == 404


def test_a_rejected_request_never_echoes_the_shared_secret(
    publisher: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    settings = idp.sign_in_settings(
        key_source="shared_secret", jwks=None, shared_secret=_SECRET, algorithms=["HS256"]
    )
    del settings["issuer"]

    access = _set_access(publisher, workspace, mode="signed_in", sign_in=settings)
    registered = publisher.post(
        f"/api/projects/{project.id}/external-apps",
        json={"allowed_origins": [], "access": {"mode": "signed_in", "sign_in": settings}},
    )

    assert access.status_code == registered.status_code == 422
    assert _SECRET not in access.text and _SECRET not in registered.text
    assert access.json()["detail"][0]["loc"][-1] == "issuer"
