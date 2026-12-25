"""The 3D Tiles proxy, at the route boundary.

The basemap proxy composes its own upstream URL from range-checked integers, so
no byte a source returns can influence the next request. This one cannot: a
tileset is a document from a third party whose contents NAME the next request,
and the guard that keeps it from being an open proxy is the rewriting. So the
cases that matter here are the escapes -- a child URI on another host, a
traversal above the configured directory, a nested tileset that would otherwise
be parsed in the browser -- plus the ordinary refusals the basemap tests already
pin for their own route: an unallowlisted host, a stale source token, an
unconfigured deployment, and a cached object served without a second fetch.

The invariant every one of them protects is one sentence: after this route
answers, no string in the response names a tile host.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from lodge_egress import UpstreamStatusError
from sqlmodel import Session

from backend.api.network import tiles3d as tiles3d_module
from backend.config import settings
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import ObjectNotFoundError

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_ROOT = "https://tiles.example.com/city/blocks/tileset.json"
_HOST = "tiles.example.com"
_SET = "city"
_SUFFIX = "CITY"
_B3DM = b"b3dm" + bytes(64)


def _tileset(*uris: str) -> bytes:
    children = [{"content": {"uri": uri}} for uri in uris]
    return json.dumps({"asset": {"version": "1.0"}, "root": {"children": children}}).encode()


class _FakeStorage:
    """The disk tier, in memory, counting every read and write."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.gets = 0
        self.puts = 0

    def get(self, key: str) -> bytes:
        self.gets += 1
        if key not in self.blobs:
            raise ObjectNotFoundError(key)
        return self.blobs[key]

    def put(self, key: str, blob: bytes, content_type: str | None = None) -> None:
        self.puts += 1
        self.blobs[key] = blob


class _Upstream:
    """Stands in for ``fetch_public_url``, recording what was asked for."""

    def __init__(self, body: bytes, content_type: str) -> None:
        self.body = body
        self.content_type = content_type
        self.urls: list[str] = []

    async def __call__(self, url: str, **_: object) -> tuple[bytes, str]:
        self.urls.append(url)
        return self.body, self.content_type


class _RefusingUpstream:
    def __init__(self, upstream_status: int) -> None:
        self.upstream_status = upstream_status
        self.urls: list[str] = []

    async def __call__(self, url: str, **_: object) -> tuple[bytes, str]:
        self.urls.append(url)
        raise UpstreamStatusError(self.upstream_status)


@pytest.fixture(autouse=True)
def _configured_set(monkeypatch: pytest.MonkeyPatch):
    """A deployment with one 3D tile set, and caches that do not leak.

    The root URLs are a validated settings field read from the environment at
    config load, so a test changes the LOADED value: setting the variable after
    the process booted configures nothing, which is true of every Lodge
    setting.
    """

    monkeypatch.setitem(settings.tiles3d_root_urls, _SUFFIX, _ROOT)
    monkeypatch.delitem(settings.tiles3d_entity_keys, _SUFFIX, raising=False)
    tiles3d_module.reset_tiles3d_caches()
    yield
    tiles3d_module.reset_tiles3d_caches()


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> _FakeStorage:
    fake = _FakeStorage()
    monkeypatch.setattr(tiles3d_module, "_cache_backend", lambda: fake)
    return fake


def _upstream(monkeypatch: pytest.MonkeyPatch, body: bytes, content_type: str) -> _Upstream:
    fetch = _Upstream(body, content_type)
    monkeypatch.setattr(tiles3d_module, "fetch_public_url", fetch)
    return fetch


def _allow_host(db_session: Session, project: Project, *hosts: str) -> None:
    project.egress_allowed_hosts = list(hosts)
    db_session.add(project)
    db_session.commit()


def _source() -> str:
    return tiles3d_module._source_token(_ROOT)


def _base(project: Project, source: str | None = None) -> str:
    return f"/api/network/tiles3d/{project.id}/{_SET}/{source or _source()}"


def _proxy_base(project: Project) -> str:
    return _base(project)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_config_names_the_set_and_its_root(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _allow_host(db_session, project, _HOST)

    response = admin_client.get(f"/api/network/tiles3d/{project.id}/{_SET}/config")

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == _source()
    assert body["reason"] is None
    # The remainder that addresses the root through the proxy, so the pane
    # never has to know where the set actually lives.
    assert body["root"] == "tileset.json"
    assert body["entity_key"] is None
    # Never cached: this is the response that tells a client its tiles are
    # stale, so a cached copy puts it one configuration change behind.
    assert response.headers["Cache-Control"] == "no-store"
    # The configured URL and host are not in the answer. Which third party a
    # deployment draws buildings from is topology, and this is readable by
    # anyone who passes ``viewer``.
    assert _HOST not in response.text


def test_config_reports_an_unconfigured_set_as_a_reason_not_an_error(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """No 3D set is the DEFAULT deployment, not a broken one. The pane draws
    no layer and says so, the same stance it takes to a missing basemap."""

    _allow_host(db_session, project, _HOST)

    response = admin_client.get(f"/api/network/tiles3d/{project.id}/nowhere/config")

    assert response.status_code == 200
    body = response.json()
    assert body["source"] is None
    assert body["reason"] == "not_configured"
    assert "LODGE_TILES3D_ROOT_URL_NOWHERE" in body["detail"]


def test_config_reports_a_host_the_project_never_allowed(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _allow_host(db_session, project, "tiles.somewhere-else.example")

    response = admin_client.get(f"/api/network/tiles3d/{project.id}/{_SET}/config")

    assert response.status_code == 200
    body = response.json()
    assert body["reason"] == "not_permitted"
    assert _HOST not in response.text


def test_config_carries_the_entity_key_declaration(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    monkeypatch.setitem(
        settings.tiles3d_entity_keys, _SUFFIX, "property:Facility:site_code:lodge_site"
    )

    body = admin_client.get(f"/api/network/tiles3d/{project.id}/{_SET}/config").json()

    assert body["entity_key"] == {
        "kind": "property",
        "batch_property": "lodge_site",
        "entity_type": "Facility",
        "property_name": "site_code",
    }


# ---------------------------------------------------------------------------
# The rewriting
# ---------------------------------------------------------------------------


def test_every_child_uri_is_rewritten_onto_this_proxy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    _upstream(
        monkeypatch,
        _tileset("a.b3dm", "north/tileset.json", "deeper/b.pnts"),
        "application/json",
    )

    response = admin_client.get(f"{_base(project)}/tileset/tileset.json")

    assert response.status_code == 200
    document = response.json()
    uris = [child["content"]["uri"] for child in document["root"]["children"]]
    assert uris == [
        f"{_proxy_base(project)}/content/a.b3dm",
        # A nested tileset goes back through the TILESET route, so the next
        # level is walked and rewritten here rather than parsed in the browser.
        f"{_proxy_base(project)}/tileset/north/tileset.json",
        f"{_proxy_base(project)}/content/deeper/b.pnts",
    ]
    # The invariant, stated over the whole response body.
    assert _HOST not in response.text
    assert "https://" not in response.text


def test_a_child_uri_on_another_host_is_removed_not_forwarded(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    _upstream(
        monkeypatch,
        _tileset("https://evil.example/x.b3dm", "ok.b3dm"),
        "application/json",
    )

    response = admin_client.get(f"{_base(project)}/tileset/tileset.json")

    assert response.status_code == 200
    children = response.json()["root"]["children"]
    # Dropped outright. A node without content is drawn as a pure bounding
    # volume, so the cost is a missing building, never a request to a host.
    assert "content" not in children[0]
    assert children[1]["content"]["uri"] == f"{_proxy_base(project)}/content/ok.b3dm"
    assert "evil.example" not in response.text


def test_a_child_uri_that_traverses_above_the_configured_directory_is_removed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    _upstream(monkeypatch, _tileset("../../secrets/dump.b3dm"), "application/json")

    response = admin_client.get(f"{_base(project)}/tileset/tileset.json")

    assert response.status_code == 200
    assert "content" not in response.json()["root"]["children"][0]
    assert "secrets" not in response.text


def test_a_nested_tileset_resolves_its_children_against_itself(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recursion has to be correct, not merely present: a child of a nested
    tileset is relative to THAT document, and resolving it against the root
    would address the wrong file for every per-directory converter output."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _tileset("model.b3dm"), "application/json")

    response = admin_client.get(f"{_base(project)}/tileset/north/tileset.json")

    assert response.status_code == 200
    assert fetch.urls == ["https://tiles.example.com/city/blocks/north/tileset.json"]
    assert (
        response.json()["root"]["children"][0]["content"]["uri"]
        == f"{_proxy_base(project)}/content/north/model.b3dm"
    )


def test_a_tileset_that_is_not_json_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The content type is checked against an EXPLICIT set, never a prefix:
    ``application/`` covers ``application/javascript`` and these bytes are
    served from this API's own origin."""

    _allow_host(db_session, project, _HOST)
    _upstream(monkeypatch, _tileset("a.b3dm"), "text/html")

    response = admin_client.get(f"{_base(project)}/tileset/tileset.json")

    assert response.status_code == 502


# ---------------------------------------------------------------------------
# Content
# ---------------------------------------------------------------------------


def test_content_is_proxied_and_cached(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _B3DM, "application/octet-stream")

    first = admin_client.get(f"{_base(project)}/content/north/model.b3dm")
    second = admin_client.get(f"{_base(project)}/content/north/model.b3dm")

    assert first.status_code == 200
    assert first.content == _B3DM
    assert first.headers["X-Content-Type-Options"] == "nosniff"
    assert fetch.urls == ["https://tiles.example.com/city/blocks/north/model.b3dm"]
    # Served from the cache the second time. A camera move asks for dozens of
    # multi-megabyte objects, and the ones already held must not be refetched.
    assert second.status_code == 200
    assert len(fetch.urls) == 1


def test_content_answers_304_when_the_caller_already_holds_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    _upstream(monkeypatch, _B3DM, "application/octet-stream")

    first = admin_client.get(f"{_base(project)}/content/model.b3dm")
    etag = first.headers["ETag"]
    second = admin_client.get(
        f"{_base(project)}/content/model.b3dm", headers={"If-None-Match": etag}
    )

    assert second.status_code == 304


@pytest.mark.parametrize(
    "path",
    ["%2e%2e/%2e%2e/secrets/dump.b3dm", "north/%2e%2e/%2e%2e/%2e%2e/etc/passwd.b3dm"],
    ids=["up-two", "through-child"],
)
def test_a_content_path_that_escapes_the_directory_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    """The path arrives from the CLIENT, so it is re-resolved and re-normalised
    rather than trusted because the server emitted one like it a moment ago.

    Percent-encoded on purpose. An HTTP client collapses a literal ``../`` out
    of the path before the request is sent, so a test written with bare dots
    exercises the client's normaliser and never reaches this guard at all --
    it passes whether or not the server has one.
    """

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _B3DM, "application/octet-stream")

    response = admin_client.get(f"{_base(project)}/content/{path}")

    assert response.status_code == 422
    # Refused before the fetch. A proxy that reaches out and then discards the
    # answer has already made the request the guard forbids.
    assert fetch.urls == []


def test_a_content_path_with_an_unlisted_suffix_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Host and directory bound which TREE may be read; the suffix allowlist
    bounds which files in it, so a set configured against a bucket that also
    holds a deployment manifest cannot be used to read it."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _B3DM, "application/octet-stream")

    response = admin_client.get(f"{_base(project)}/content/manifest.yaml")

    assert response.status_code == 422
    assert fetch.urls == []


def test_a_nested_tileset_cannot_be_fetched_through_the_content_route(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sent to ``/content/`` a tileset would reach the browser unrewritten and
    be parsed there, which is the second-level escape the rewriting exists to
    prevent."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _tileset("a.b3dm"), "application/json")

    response = admin_client.get(f"{_base(project)}/content/north/tileset.json")

    assert response.status_code == 422
    assert fetch.urls == []


def test_content_of_the_wrong_declared_type_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    _upstream(monkeypatch, _B3DM, "image/svg+xml")

    response = admin_client.get(f"{_base(project)}/content/model.b3dm")

    assert response.status_code == 502


def test_a_missing_tile_is_remembered_rather_than_refetched(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A converted set with holes answers 404 for every hole, and refetching
    them on every camera move spends the budget the visible tiles wait on."""

    _allow_host(db_session, project, _HOST)
    fetch = _RefusingUpstream(404)
    monkeypatch.setattr(tiles3d_module, "fetch_public_url", fetch)

    first = admin_client.get(f"{_base(project)}/content/gone.b3dm")
    second = admin_client.get(f"{_base(project)}/content/gone.b3dm")

    assert first.status_code == 404
    assert second.status_code == 404
    assert len(fetch.urls) == 1


# ---------------------------------------------------------------------------
# Authorisation and configuration state
# ---------------------------------------------------------------------------


def test_a_host_the_project_never_allowed_is_refused_before_the_fetch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, "tiles.somewhere-else.example")
    fetch = _upstream(monkeypatch, _B3DM, "application/octet-stream")

    response = admin_client.get(f"{_base(project)}/content/model.b3dm")

    assert response.status_code == 403
    assert "egress allowlist" in response.json()["detail"]
    assert _HOST not in response.json()["detail"]
    assert fetch.urls == []


def test_a_stale_source_token_is_gone_rather_than_served(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pane open across a configuration change reloads instead of quietly
    mixing two generations of one set."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _B3DM, "application/octet-stream")

    response = admin_client.get(f"{_base(project, 'f' * 16)}/content/model.b3dm")

    assert response.status_code == 410
    assert fetch.urls == []


def test_an_unconfigured_set_answers_409_on_the_serving_routes(
    admin_client: TestClient, db_session: Session, project: Project, storage: _FakeStorage
) -> None:
    _allow_host(db_session, project, _HOST)

    response = admin_client.get(
        f"/api/network/tiles3d/{project.id}/nowhere/{_source()}/content/model.b3dm"
    )

    assert response.status_code == 409


def test_a_malformed_source_token_is_rejected_before_the_project_lookup(
    admin_client: TestClient, db_session: Session, project: Project, storage: _FakeStorage
) -> None:
    _allow_host(db_session, project, _HOST)

    response = admin_client.get(f"{_base(project, 'not-hex')}/content/model.b3dm")

    assert response.status_code == 422


def test_an_unknown_project_is_not_found(admin_client: TestClient, storage: _FakeStorage) -> None:
    response = admin_client.get(f"/api/network/tiles3d/{uuid.uuid4()}/{_SET}/config")

    assert response.status_code in (403, 404)


# ---------------------------------------------------------------------------
# Entity resolution
# ---------------------------------------------------------------------------


def test_entity_resolution_is_409_when_no_property_key_is_declared(
    admin_client: TestClient, db_session: Session, project: Project, storage: _FakeStorage
) -> None:
    """An ``entity_id`` declaration needs no round trip and the pane makes
    none; an unconfigured set has no key to resolve. Both are configuration
    states rather than failures."""

    _allow_host(db_session, project, _HOST)

    response = admin_client.get(f"{_base(project)}/entity/SITE-1")

    assert response.status_code == 409


def test_entity_resolution_answers_nothing_for_an_unknown_key(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    monkeypatch.setitem(
        settings.tiles3d_entity_keys, _SUFFIX, "property:Facility:site_code:lodge_site"
    )

    response = admin_client.get(f"{_base(project)}/entity/SITE-DOES-NOT-EXIST")

    assert response.status_code == 200
    assert response.json() == {"entity_id": None}
