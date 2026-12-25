"""A published app serves anonymous visitors from its one project, read-only."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID, _token_for
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_operation

pytestmark = pytest.mark.integration

_JS = 'export default function App() { return "public"; }\n'
_THEME = {"mode": "light", "tone": "neutral", "tokens": {"--background": "oklch(1 0 0)"}}


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        mention_count=1,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _app_workspace(publisher: TestClient, project: Project) -> dict:
    created = publisher.post(
        "/api/app-workspaces", json={"project_id": str(project.id), "name": "Roster"}
    )
    assert created.status_code == 201, created.text
    return created.json()


def _open_to_anyone_with_the_link(publisher: TestClient, workspace: dict) -> None:
    """Choose the anonymous audience; a hosted app is for its organization otherwise."""
    access = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": "link"}
    )
    assert access.status_code == 200, access.text
    assert access.json()["mode"] == "link"


def _publish(
    publisher: TestClient,
    workspace: dict,
    javascript: str = _JS,
    theme: dict = _THEME,
    *,
    anyone_with_the_link: bool = True,
) -> dict:
    """Publish ``workspace``. Opens it to anyone with the link unless the caller
    passes ``anyone_with_the_link=False`` to keep the access it already chose."""
    if anyone_with_the_link:
        _open_to_anyone_with_the_link(publisher, workspace)
    response = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={
            "revision": workspace["revision"],
            "javascript": javascript,
            "css": ".app{color:red}",
            "theme": theme,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["publication"]


def _page(visitor: TestClient, token: str, **params: Any):
    return visitor.get(
        f"/api/public-apps/{token}/ontology/entities/page",
        params={"view": "summary", "limit": 50, **params},
    )


def _names(response) -> set[str]:
    return {row["canonical_name"] for row in response.json()["items"]}


def _other_project(session: Session, owner: User) -> Project:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Other project",
        owner_id=owner.id,
    )
    session.add(other)
    session.commit()
    return other


def test_publish_serves_manifest_and_immutable_bundle_without_sign_in(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    publication = _publish(publisher, workspace)
    token = publication["token"]
    assert token.startswith("exapp_") and publication["revision"] == workspace["revision"]

    manifest = visitor.get(f"/api/public-apps/{token}")
    assert manifest.status_code == 200, manifest.text
    body = manifest.json()
    sha = hashlib.sha256(_JS.encode()).hexdigest()
    assert body["bundle"]["sha256"] == sha
    assert body["bundle"]["url"] == f"/api/public-apps/{token}/bundle/{sha}"
    assert body["css"] == ".app{color:red}" and body["theme"] == _THEME
    assert {
        "method": "POST",
        "path": "/ontology/entities/page",
        "source_path": "/ontology/entities/page",
    } in body["routes"]
    assert manifest.headers["cache-control"] == "public, no-cache"
    assert manifest.headers["access-control-allow-origin"] == "*"
    again = visitor.get(
        f"/api/public-apps/{token}", headers={"If-None-Match": manifest.headers["etag"]}
    )
    assert again.status_code == 304

    bundle = visitor.get(body["bundle"]["url"], headers={"Accept-Encoding": "identity"})
    assert bundle.status_code == 200
    assert bundle.text == _JS
    assert bundle.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert bundle.headers["content-type"].startswith("text/javascript")
    assert bundle.headers["etag"] == f'"{sha}"'
    revalidated = visitor.get(body["bundle"]["url"], headers={"If-None-Match": f'"{sha}"'})
    assert revalidated.status_code == 304
    raw = visitor.get(
        body["bundle"]["url"], headers={"Accept-Encoding": "gzip"}, follow_redirects=False
    )
    assert raw.headers.get("content-encoding") == "gzip" or raw.content == _JS.encode()
    assert visitor.get(f"/api/public-apps/{token}/bundle/{'0' * 64}").status_code == 404

    state = publisher.get(f"/api/app-workspaces/{workspace['id']}/publication").json()
    assert state["can_manage"] is True and state["publication"]["token"] == token


def test_public_reads_are_confined_to_the_published_project(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    mine = _entity(db_session, project, "Published Person")
    other = _other_project(db_session, admin_user)
    foreign = _entity(db_session, other, "Foreign Person")
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    page = _page(visitor, token)
    assert page.status_code == 200, page.text
    assert _names(page) == {"Published Person"}
    # A project the app does not read is refused as a missing one is.
    smuggled = _page(visitor, token, project_id=str(other.id))
    assert (smuggled.status_code, smuggled.json()) == (404, {"detail": "Not found"})

    detail = visitor.get(f"/api/public-apps/{token}/ontology/entities/{mine.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["canonical_name"] == "Published Person"
    assert not {"sources", "property_provenance", "proposal_counts"} & set(detail.json())
    # A published-app viewer is not told which project owns the record.
    assert detail.json()["project_id"] is None
    cross = visitor.get(f"/api/public-apps/{token}/ontology/entities/{foreign.id}")
    assert cross.status_code == 404 and cross.json() == {"detail": "Not found"}

    batch = visitor.post(
        f"/api/public-apps/{token}/ontology/entities/batch",
        json={"entity_ids": [str(mine.id), str(foreign.id)], "view": "summary"},
    )
    assert batch.status_code == 200, batch.text
    assert [row["id"] for row in batch.json()["items"]] == [str(mine.id)]

    # The same read as a cacheable GET, its body base64url-encoded in ``q``.
    query = (
        base64.urlsafe_b64encode(
            json.dumps(
                {"entity_ids": [str(foreign.id), str(mine.id)], "view": "summary"},
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        )
        .decode()
        .rstrip("=")
    )
    as_get = visitor.get(f"/api/public-apps/{token}/ontology/entities/batch", params={"q": query})
    assert as_get.status_code == 200, as_get.text
    assert [row["id"] for row in as_get.json()["items"]] == [str(mine.id)]
    assert as_get.headers["cache-control"].startswith("public, max-age=")
    assert (
        visitor.get(
            f"/api/public-apps/{token}/ontology/entities/batch", params={"q": "!!"}
        ).status_code
        == 422
    )


def test_public_reads_are_cacheable_and_revalidate(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "Cached Person")
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    first = _page(visitor, token)
    assert first.status_code == 200
    assert first.headers["cache-control"] == (
        f"public, max-age={settings.public_app_cache_max_age_seconds}, "
        f"stale-while-revalidate={settings.public_app_cache_stale_while_revalidate_seconds}"
    )
    assert first.headers["vary"] == "Authorization, Accept-Encoding"
    etag = first.headers["etag"]
    second = _page(visitor, token, **{})
    assert second.headers["etag"] == etag
    revalidated = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/page",
        params={"view": "summary", "limit": 50},
        headers={"If-None-Match": etag},
    )
    assert revalidated.status_code == 304
    assert revalidated.headers["etag"] == etag


@pytest.mark.parametrize("operations", [("read", "embed"), ("embed",)])
def test_marked_entities_are_withheld_from_the_public(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    operations: tuple[str, ...],
) -> None:
    open_entity = _entity(db_session, project, "Open Person")
    secret = _entity(db_session, project, "Marked Person")
    open_id, secret_id = open_entity.id, secret.id
    defined = define_dimension(db_session, project, "public_visibility", ["staff"])
    if "read" in operations:
        restrict_entity(db_session, defined, secret.id, "staff")
    if "embed" in operations:
        restrict_operation(db_session, defined, "entity", secret.id, "embed", "staff")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]

    assert _names(_page(visitor, token)) == {"Open Person"}
    assert visitor.get(f"/api/public-apps/{token}/ontology/entities/{secret_id}").status_code == 404
    batch = visitor.post(
        f"/api/public-apps/{token}/ontology/entities/batch",
        json={"entity_ids": [str(secret_id), str(open_id)], "view": "summary"},
    )
    assert [row["id"] for row in batch.json()["items"]] == [str(open_id)]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/ontology/entities"),
        ("PATCH", "/ontology/entities/{entity}/profile"),
        ("POST", "/ontology/entities/{entity}/timeseries/score/observations"),
        ("DELETE", "/ontology/entities/{entity}"),
        ("PUT", "/ontology/entities/page"),
        ("GET", "/ontology/entities/{entity}/lifecycle"),
    ],
)
def test_public_routes_refuse_unlisted_writes_and_reads(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    method: str,
    path: str,
) -> None:
    entity = _entity(db_session, project, "Write Target")
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    response = visitor.request(
        method, f"/api/public-apps/{token}{path.format(entity=entity.id)}", json={}
    )
    assert response.status_code in (404, 405), response.text
    db_session.refresh(entity)
    assert entity.canonical_name == "Write Target"


def test_revoked_and_unknown_links_are_one_uniform_404(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "Revoked Person")
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]
    manifest = visitor.get(f"/api/public-apps/{token}").json()

    revoked = publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication")
    assert revoked.status_code == 204
    probes = [
        f"/api/public-apps/{token}",
        manifest["bundle"]["url"],
        f"/api/public-apps/{token}/ontology/entities/page",
        f"/api/public-apps/{token}/ontology/entities/{entity.id}",
        f"/api/public-apps/exapp_{'0' * 48}",
        "/api/public-apps/not-a-token",
        f"/api/public-apps/{'x' * 4000}",
    ]
    bodies = []
    for probe in probes:
        response = visitor.get(probe)
        assert response.status_code == 404, (probe, response.text)
        bodies.append(response.json())
    assert all(body == {"detail": "Not found"} for body in bodies)
    assert (
        publisher.get(f"/api/app-workspaces/{workspace['id']}/publication").json()["publication"]
        is None
    )
    assert publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication").status_code == 404


def test_republish_keeps_the_link_and_serves_the_new_revision(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    first = _publish(publisher, workspace)
    old_url = visitor.get(f"/api/public-apps/{first['token']}").json()["bundle"]["url"]
    updated = publisher.patch(
        f"/api/app-workspaces/{workspace['id']}",
        json={
            "expected_revision": workspace["revision"],
            "source_files": {**workspace["source_files"], "src/v2.ts": "export const v = 2;\n"},
        },
    )
    assert updated.status_code == 200, updated.text
    workspace = updated.json()
    assert workspace["revision"] > first["revision"]

    stale = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={"revision": workspace["revision"] - 1, "javascript": _JS, "theme": _THEME},
    )
    assert stale.status_code == 409

    second = _publish(publisher, workspace, javascript=_JS + "// v2\n")
    assert second["token"] == first["token"] and second["id"] == first["id"]
    assert second["revision"] == workspace["revision"]
    manifest = visitor.get(f"/api/public-apps/{first['token']}").json()
    assert manifest["revision"] == workspace["revision"]
    assert manifest["bundle"]["url"] != old_url
    # A visitor who loaded the previous manifest still gets its bundle.
    assert visitor.get(old_url).status_code == 200


def test_publishing_needs_app_write_and_the_integration_capability(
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
    admin_headers = {"Authorization": publisher.headers["Authorization"]}
    editor_headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    url = f"/api/app-workspaces/{workspace['id']}/publication"
    state = publisher.get(url, headers=editor_headers)
    assert state.status_code == 200
    assert state.json() == {
        "writeback_warnings": [],
        "writeback_review": None,
        "publication": None,
        "can_manage": False,
    }
    refused = publisher.post(
        url,
        json={"revision": workspace["revision"], "javascript": _JS, "theme": _THEME},
        headers=editor_headers,
    )
    assert refused.status_code == 403
    _publish(publisher, workspace)
    seen = publisher.get(url, headers=editor_headers).json()
    assert seen["publication"]["token"] is None
    assert publisher.delete(url, headers=editor_headers).status_code == 403
    assert publisher.get(url, headers=admin_headers).json()["publication"]["token"]


@pytest.mark.parametrize(
    ("javascript", "theme"),
    [
        ("<html></html>", _THEME),
        (_JS, {"mode": "sepia", "tone": "neutral", "tokens": {}}),
        (_JS, {"mode": "light", "tokens": {"--background": "red; } body { x"}}),
        (_JS, {"mode": "light", "tokens": {"--x": "url(https://evil.example/a.png)"}}),
        (_JS, {"mode": "light", "tokens": {"color": "red"}}),
        (_JS, {"mode": "system", "default_appearance": "sepia"}),
        (_JS, {"mode": "dark", "default_appearance": "light"}),
    ],
)
def test_publish_refuses_unsafe_content(
    publisher: TestClient, project: Project, javascript: str, theme: dict
) -> None:
    workspace = _app_workspace(publisher, project)
    response = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={"revision": workspace["revision"], "javascript": javascript, "theme": theme},
    )
    assert response.status_code == 422, response.text


def test_a_default_appearance_is_stored_reported_and_served_without_pinning(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    theme = {"mode": "system", "tone": "neutral", "default_appearance": "dark"}

    publication = _publish(publisher, workspace, theme=theme)

    # The viewer still switches: the mode stays system, only the default changes.
    assert publication["theme_mode"] == "system"
    assert publication["default_appearance"] == "dark"
    url = f"/api/app-workspaces/{workspace['id']}/publication"
    assert publisher.get(url).json()["publication"]["default_appearance"] == "dark"
    manifest = visitor.get(f"/api/public-apps/{publication['token']}").json()
    assert manifest["theme"] == {**theme, "tokens": {}}

    # Republishing without a default goes back to following the device.
    republished = _publish(publisher, workspace, theme={"mode": "system"})
    assert republished["default_appearance"] == "system"
    manifest = visitor.get(f"/api/public-apps/{publication['token']}").json()
    assert manifest["theme"]["default_appearance"] == "system"


def test_a_logo_is_cleaned_stored_reported_and_served(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        '<script>alert(1)</script><path d="M0 0h10v10H0z" onclick="x()"/></svg>'
    )

    publication = _publish(publisher, workspace, theme={"mode": "system", "logo": svg})

    logo = publication["logo"]
    assert logo.startswith("data:image/svg+xml;base64,")
    cleaned = base64.b64decode(logo.split(",", 1)[1]).decode()
    assert "script" not in cleaned and "onclick" not in cleaned and "<path" in cleaned
    # The app itself never shows the logo, so its manifest does not carry it.
    manifest = visitor.get(f"/api/public-apps/{publication['token']}").json()
    assert manifest["theme"]["mode"] == "system"
    assert "logo" not in manifest["theme"] and "logo" not in manifest
    # The theme is complete on each publish: republishing without a logo removes it.
    assert _publish(publisher, workspace, theme={"mode": "system"})["logo"] is None


def test_a_logo_naming_another_origin_is_refused(publisher: TestClient, project: Project) -> None:
    workspace = _app_workspace(publisher, project)
    response = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={
            "revision": workspace["revision"],
            "javascript": _JS,
            "theme": {"mode": "system", "logo": "https://cdn.example/logo.png"},
        },
    )
    assert response.status_code == 422, response.text
    assert "Outside URLs" in response.text


def test_a_pinned_publication_reports_no_default_appearance(
    publisher: TestClient, project: Project
) -> None:
    publication = _publish(publisher, _app_workspace(publisher, project))

    assert publication["theme_mode"] == "light"
    assert publication["default_appearance"] == "system"


def test_public_requests_take_the_publication_lane_not_the_tenant_lane(
    publisher: TestClient, visitor: TestClient, project: Project, monkeypatch
) -> None:
    from backend.modules.metering import request_admission

    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    taken: list[str] = []
    acquire = request_admission.admission.leases.acquire

    async def recording(scope: str, limit: int):
        taken.append(scope)
        return await acquire(scope, limit)

    monkeypatch.setattr(request_admission.admission.leases, "acquire", recording)
    response = visitor.get(
        f"/api/public-apps/{token}", headers={"X-Lodge-Visitor": "visitor-0123456789abcdef"}
    )
    assert response.status_code == 200
    assert [scope.split(":")[0] for scope in taken] == ["pub", "pubv", "pubip"]
    assert str(project.tenant_id) not in taken

    monkeypatch.setattr(settings, "public_app_max_concurrent_per_visitor", 0)
    refused = visitor.get(
        f"/api/public-apps/{token}", headers={"X-Lodge-Visitor": "visitor-0123456789abcdef"}
    )
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "1"
    assert refused.json()["detail"]["code"] == "concurrency_exhausted"


def test_bundle_bytes_are_stored_compressed_and_content_addressed(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    from sqlmodel import select

    from backend.models.workspaces.app_publications import PublicAppBundle, PublicAppPublication

    workspace = _app_workspace(publisher, project)
    _publish(publisher, workspace)
    _publish(publisher, workspace)
    publication = db_session.exec(select(PublicAppPublication)).one()
    bundles = db_session.exec(select(PublicAppBundle)).all()
    assert len(bundles) == 1
    assert gzip.decompress(bundles[0].gzip_body) == _JS.encode()
    assert bundles[0].sha256 == publication.bundle_sha256
    # Neither the link nor anything it could be recovered from without the
    # deployment secret is stored.
    assert publication.token_hash != publication.token_nonce
    assert "exapp_" not in json.dumps(publication.model_dump(mode="json"))


def test_traversal_is_served_publicly_and_withholds_marked_entities(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.entities import EntityRelationship

    coach = _entity(db_session, project, "Head Coach")
    team = _entity(db_session, project, "Team")
    hidden = _entity(db_session, project, "Hidden Team")
    for target in (team, hidden):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=coach.id,
                to_entity_id=target.id,
                relationship_type="coaches_team",
            )
        )
    db_session.flush()
    defined = define_dimension(db_session, project, "public_traversal", ["staff"])
    restrict_operation(db_session, defined, "entity", hidden.id, "embed", "staff")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    body = {
        "start_entity_ids": [str(coach.id)],
        "relationship_types": ["coaches_team"],
        "direction": "out",
        "max_depth": 1,
    }

    posted = visitor.post(f"/api/public-apps/{token}/ontology/relationships/traverse", json=body)
    assert posted.status_code == 200, posted.text
    assert {edge["to_entity_id"] for edge in posted.json()["edges"]} == {str(team.id)}

    query = (
        base64.urlsafe_b64encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode())
        .decode()
        .rstrip("=")
    )
    as_get = visitor.get(
        f"/api/public-apps/{token}/ontology/relationships/traverse", params={"q": query}
    )
    assert as_get.status_code == 200, as_get.text
    assert {edge["to_entity_id"] for edge in as_get.json()["edges"]} == {str(team.id)}
    assert as_get.headers["cache-control"].startswith("public, max-age=")


def _slow_answer_refs(*statements: str):
    from sqlalchemy import text

    def slow(session, **_kwargs):
        for statement in statements:
            session.execute(text(statement))
        return []

    return slow


def _batch(client: TestClient, path: str, entity: Entity, **kwargs: Any):
    return client.post(path, json={"entity_ids": [str(entity.id)], "view": "summary"}, **kwargs)


def test_a_slow_public_read_is_cut_off_but_a_signed_in_read_is_not(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    from backend.api.ontology import entity_ref_reads

    mine = _entity(db_session, project, "Slow Person")
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    monkeypatch.setattr(settings, "public_app_statement_timeout_ms", 200)
    monkeypatch.setattr(entity_ref_reads, "answer_refs", _slow_answer_refs("SELECT pg_sleep(1)"))

    # Signed in first: the test client shares one database transaction, which
    # the public read's cancellation leaves aborted.
    signed_in = _batch(
        publisher, "/api/ontology/entities/batch", mine, params={"project_id": str(project.id)}
    )
    assert signed_in.status_code == 200, signed_in.text

    public = _batch(visitor, f"/api/public-apps/{token}/ontology/entities/batch", mine)
    assert public.status_code == 503, public.text
    assert public.headers["retry-after"] == "5"
    assert public.headers["cache-control"] == "no-store"
    assert public.json()["detail"]["code"] == "public_read_budget_exceeded"


def test_the_budget_ends_with_the_transaction_that_ran_under_it(engine: Any) -> None:
    from sqlalchemy import text

    from backend.core.db.statement_budget import statement_budget

    with engine.connect() as connection:
        default = connection.execute(text("SHOW statement_timeout")).scalar_one()
        connection.commit()
        with statement_budget(statement_ms=200, total_seconds=5):
            assert connection.execute(text("SHOW statement_timeout")).scalar_one() == "200ms"
            connection.execute(text("SET LOCAL statement_timeout = '60s'"))
            assert connection.execute(text("SHOW statement_timeout")).scalar_one() == "200ms"
            connection.commit()
        assert connection.execute(text("SHOW statement_timeout")).scalar_one() == default


def test_a_public_read_cannot_raise_its_own_statement_timeout(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    from backend.api.ontology import entity_ref_reads

    mine = _entity(db_session, project, "Clamped Person")
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    monkeypatch.setattr(settings, "public_app_statement_timeout_ms", 200)
    monkeypatch.setattr(
        entity_ref_reads,
        "answer_refs",
        _slow_answer_refs("SET LOCAL statement_timeout = '60s'", "SELECT pg_sleep(1)"),
    )
    response = _batch(visitor, f"/api/public-apps/{token}/ontology/entities/batch", mine)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "public_read_budget_exceeded"


def test_a_public_read_stops_when_its_overall_budget_is_spent(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    from backend.api.ontology import entity_ref_reads

    mine = _entity(db_session, project, "Budget Person")
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    monkeypatch.setattr(settings, "public_app_request_budget_seconds", 0.6)
    monkeypatch.setattr(
        entity_ref_reads,
        "answer_refs",
        _slow_answer_refs(*["SELECT pg_sleep(0.25)"] * 4),
    )
    response = _batch(visitor, f"/api/public-apps/{token}/ontology/entities/batch", mine)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "public_read_budget_exceeded"


def test_publishing_from_a_branch_is_refused_with_a_clear_409(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    from backend.models.project_branches import ProjectBranch

    workspace = _app_workspace(publisher, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    response = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={"revision": workspace["revision"], "javascript": _JS, "theme": _THEME},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Public apps serve Main. Publish the app from Main."


def test_a_stamp_left_on_a_pooled_connection_does_not_skip_the_next_budget(engine: Any) -> None:
    from sqlalchemy import text

    from backend.core.db.statement_budget import _STAMPED_KEY, statement_budget

    # A connection returned through the pool's own reset fires no ``rollback``
    # event; its record still carries the stamp of a transaction that is gone.
    raw = engine.raw_connection()
    raw.info[_STAMPED_KEY] = 200
    raw.close()

    with engine.connect() as connection, statement_budget(statement_ms=200, total_seconds=5):
        assert connection.execute(text("SHOW statement_timeout")).scalar_one() == "200ms"
