"""An app the owner builds on the SDKs reads a project through a public app id."""

from __future__ import annotations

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
from backend.tests.api.modeling.test_public_app_serving import _entity
from backend.tests.conftest import _token_for
from backend.tests.support import public_app_tokens as idp

pytestmark = pytest.mark.integration

_ORIGIN = "https://fans.example.com"
_DEV_ORIGIN = "http://localhost:5173"


@pytest.fixture(autouse=True)
def _fresh_key_cache() -> Iterator[None]:
    signing_keys.clear_cache()
    yield
    signing_keys.clear_cache()


def _supabase_access() -> dict[str, Any]:
    """Supabase's asymmetric (ES256) signing keys, with the preset's derived values."""

    return {
        "mode": "signed_in",
        "sign_in": {
            "provider": "supabase",
            "provider_input": {"project_url": idp.SUPABASE_URL},
            "issuer": idp.SUPABASE_ISSUER,
            "audiences": ["authenticated"],
            "key_source": "jwks",
            "jwks": idp.jwks(idp.public_jwk(idp.ec_key("supabase"), "sb1", "ES256")),
            "algorithms": ["ES256", "RS256"],
            "claims": ["sub", "email", "user_metadata"],
        },
    }


def _supabase_token(**overrides: Any) -> str:
    return idp.token(
        idp.ec_key("supabase"),
        kid="sb1",
        alg="ES256",
        iss=idp.SUPABASE_ISSUER,
        aud="authenticated",
        role="authenticated",
        user_metadata={"team": "Badgers"},
        **overrides,
    )


def _register(publisher: TestClient, project: Project, access: dict[str, Any], **body: Any):
    return publisher.post(
        f"/api/projects/{project.id}/external-apps",
        json={
            "name": "Fan site",
            "allowed_origins": [_ORIGIN, _DEV_ORIGIN],
            "access": access,
            **body,
        },
    )


def _app_id(publisher: TestClient, project: Project, access: dict[str, Any] | None = None) -> str:
    response = _register(publisher, project, access or _supabase_access())
    assert response.status_code == 201, response.text
    return response.json()["app_id"]


def _page(client: TestClient, app_id: str, headers: dict[str, str] | None = None):
    return client.get(
        f"/api/public-apps/{app_id}/ontology/entities/page",
        params={"view": "summary", "limit": 50},
        headers=headers or {},
    )


def test_an_external_app_reads_with_a_supabase_token_and_not_without(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "Bucky Badger")
    registered = _register(publisher, project, _supabase_access())
    assert registered.status_code == 201, registered.text
    app = registered.json()
    assert app["app_id"].startswith("lapp_") and len(app["app_id"]) == 37
    assert app["allowed_origins"] == [_ORIGIN, _DEV_ORIGIN]
    assert app["access"]["sign_in"]["shared_secret_set"] is False

    signed_in = _page(visitor, app["app_id"], {"Authorization": f"Bearer {_supabase_token()}"})
    anonymous = _page(visitor, app["app_id"])
    viewer = visitor.get(
        f"/api/public-apps/{app['app_id']}/viewer",
        headers={"Authorization": f"Bearer {_supabase_token(sub='user-uuid')}"},
    )

    assert signed_in.status_code == 200, signed_in.text
    assert {row["canonical_name"] for row in signed_in.json()["items"]} == {"Bucky Badger"}
    assert signed_in.headers["cache-control"] == "private, no-cache"
    assert anonymous.status_code == 401
    assert anonymous.json()["detail"]["code"] == "sign_in_required"
    body = viewer.json()
    assert (body["signed_in"], body["subject"]) == (True, "user-uuid")
    assert body["claims"] == {
        "sub": "user-uuid",
        "email": "ada@example.com",
        "user_metadata": {"team": "Badgers"},
    }
    assert body["guest"]["method"] == "identity_provider"
    # No bundle: an external app has no manifest or bundle to serve.
    assert (
        visitor.get(
            f"/api/public-apps/{app['app_id']}",
            headers={"Authorization": f"Bearer {_supabase_token()}"},
        ).status_code
        == 404
    )


def test_an_external_app_is_anonymous_only_when_explicitly_chosen(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    refused = _register(publisher, project, {"mode": "link"})
    allowed = _register(publisher, project, {"mode": "link", "acknowledge_anonymous": True})

    assert refused.status_code == 422
    assert "anyone with the app id" in refused.json()["detail"]
    assert allowed.status_code == 201, allowed.text
    page = _page(visitor, allowed.json()["app_id"])
    assert page.status_code == 200
    assert page.headers["cache-control"].startswith("public, max-age=")


def test_an_unknown_or_revoked_app_id_is_a_404(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    registered = _register(publisher, project, _supabase_access()).json()
    token = {"Authorization": f"Bearer {_supabase_token()}"}
    assert _page(visitor, "lapp_" + "0" * 32, token).status_code == 404
    assert _page(visitor, "lapp_short", token).status_code == 404

    revoked = publisher.delete(f"/api/projects/{project.id}/external-apps/{registered['id']}")

    assert revoked.status_code == 204
    gone = _page(visitor, registered["app_id"], token)
    assert gone.status_code == 404 and gone.json() == {"detail": "Not found"}
    listed = publisher.get(f"/api/projects/{project.id}/external-apps").json()
    assert listed == {
        "writeback_warnings": [],
        "writeback_review": {"scope": "project", "can_configure": True, "sources": [], "sends": []},
        "apps": [],
        "can_manage": True,
    }


def test_cors_answers_the_apps_own_origins_only(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    app_id = _app_id(publisher, project)
    url = f"/api/public-apps/{app_id}/ontology/entities/page"
    preflight = {
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization",
    }

    allowed = visitor.options(url, headers={"Origin": _ORIGIN, **preflight})
    local = visitor.options(url, headers={"Origin": _DEV_ORIGIN, **preflight})
    denied = visitor.options(url, headers={"Origin": "https://evil.example.com", **preflight})
    unknown = visitor.options(
        f"/api/public-apps/lapp_{'0' * 32}/viewer", headers={"Origin": _ORIGIN, **preflight}
    )

    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-origin"] == _ORIGIN
    assert "Authorization" in allowed.headers["access-control-allow-headers"]
    assert "access-control-allow-credentials" not in allowed.headers
    assert allowed.headers["vary"] == "Origin"
    assert local.status_code == 204
    assert denied.status_code == unknown.status_code == 403
    assert "access-control-allow-origin" not in denied.headers

    token = {"Authorization": f"Bearer {_supabase_token()}"}
    read = _page(visitor, app_id, {**token, "Origin": _ORIGIN})
    foreign = _page(visitor, app_id, {**token, "Origin": "https://evil.example.com"})
    refused = _page(visitor, app_id, {"Origin": _ORIGIN})

    assert read.status_code == 200
    assert read.headers["access-control-allow-origin"] == _ORIGIN
    assert "ETag" in read.headers["access-control-expose-headers"]
    assert "Origin" in read.headers["vary"]
    assert "access-control-allow-credentials" not in read.headers
    assert foreign.status_code == 200
    assert "access-control-allow-origin" not in foreign.headers
    # A refusal is readable by the app, so it can send its user to sign in.
    assert refused.status_code == 401
    assert refused.headers["access-control-allow-origin"] == _ORIGIN


def test_external_app_users_are_admitted_per_app_and_subject(
    publisher: TestClient, visitor: TestClient, project: Project, monkeypatch
) -> None:
    from backend.modules.metering import request_admission

    first = _app_id(publisher, project)
    second = _app_id(publisher, project)
    taken: list[str] = []
    acquire = request_admission.admission.leases.acquire

    async def recording(scope: str, limit: int):
        taken.append(scope)
        return await acquire(scope, limit)

    monkeypatch.setattr(request_admission.admission.leases, "acquire", recording)
    for app_id, subject in ((first, "ada"), (first, "grace"), (second, "ada")):
        token = {"Authorization": f"Bearer {_supabase_token(sub=subject)}"}
        assert _page(visitor, app_id, token).status_code == 200

    apps = [scope for scope in taken if scope.startswith("pub:")]
    visitors = [scope for scope in taken if scope.startswith("pubv:")]
    assert apps[0] == apps[1] != apps[2]
    assert len(set(visitors)) == 3


def test_registering_an_app_takes_the_publishing_capabilities_and_is_audited(
    publisher: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()
    editor = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    base = f"/api/projects/{project.id}/external-apps"

    refused = publisher.post(
        base,
        json={"name": "Fan site", "allowed_origins": [_ORIGIN], "access": _supabase_access()},
        headers=editor,
    )
    listed = publisher.get(base, headers=editor)
    app = _register(publisher, project, _supabase_access()).json()
    renamed = publisher.patch(
        f"{base}/{app['id']}", json={"name": "Fans", "allowed_origins": [_ORIGIN]}
    )
    bad_origins = publisher.patch(
        f"{base}/{app['id']}", json={"allowed_origins": ["http://fans.example.com"]}
    )

    assert refused.status_code == 403
    assert listed.json() == {
        "writeback_warnings": [],
        "writeback_review": None,
        "apps": [],
        "can_manage": False,
    }
    assert renamed.status_code == 200 and renamed.json()["allowed_origins"] == [_ORIGIN]
    assert bad_origins.status_code == 422
    events = {
        row.event_type
        for row in db_session.exec(select(AuditLog).where(AuditLog.target_id == app["id"])).all()
    }
    assert events == {
        "external_app.registered",
        "public_app.access_changed",
        "external_app.updated",
    }
