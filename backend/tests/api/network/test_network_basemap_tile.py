"""The basemap tile proxy, at the route boundary.

This is the one route in the geographic pane that fetches a third-party URL on
the server's behalf, with a coordinate triple and a style label taken straight
out of the path. Everything that keeps that from being an open proxy or an
unbounded fetch surface is a refusal, and a refusal that nothing exercises is a
refusal nobody notices losing:

* the configured host must come from deployment-owned basemap configuration,
  so customers do not have to approve Lodge's own map infrastructure;
* what comes back must declare itself an image, because these bytes are served
  from this API's origin and ``image/svg+xml`` is a scriptable document;
* the coordinates must name a tile that exists at that zoom, before any of the
  work above is done;
* and a tile already held must be answered from the cache rather than fetched
  again, which is what makes a pan survivable.

The cache's TIER is pinned here too. A tile cached in remote object storage
costs more to read than to refetch, so the cache made the route slower than no
cache at all; the tests at the end of this file are what keep tiles on the
replica's own disk on a deployment whose object storage is Azure Blob.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from anyio.from_thread import start_blocking_portal
from fastapi.testclient import TestClient
from lodge_egress import UpstreamStatusError
from sqlmodel import Session

from backend.api.network import basemap as basemap_module
from backend.config import Settings, settings
from backend.core.sandbox.basemap_egress import allowlist_cache
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_TEMPLATE = "https://tiles.example.com/{z}/{x}/{y}.png"
_HOST = "tiles.example.com"
# A one-pixel PNG. Only the bytes matter; nothing here decodes it.
_TILE = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6300010000050001"
)


class _FakeStorage:
    """The lower cache tier, in memory, counting every read and write."""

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

    def __init__(self, *, body: bytes = _TILE, content_type: str = "image/png") -> None:
        self.body = body
        self.content_type = content_type
        self.urls: list[str] = []
        self.calls: list[dict[str, object]] = []

    async def __call__(self, url: str, **kwargs: object) -> tuple[bytes, str]:
        self.urls.append(url)
        self.calls.append(kwargs)
        return self.body, self.content_type


class _RefusingUpstream:
    """Stands in for a source that answers with a status instead of a tile."""

    def __init__(self, upstream_status: int) -> None:
        self.upstream_status = upstream_status
        self.urls: list[str] = []

    async def __call__(self, url: str, **_: object) -> tuple[bytes, str]:
        self.urls.append(url)
        raise UpstreamStatusError(self.upstream_status)


def _configure_template(monkeypatch: pytest.MonkeyPatch, suffix: str, template: str) -> None:
    """Configure one style's tile template, keyed by its env-var suffix.

    The templates are a validated settings field read from the environment at
    config load, so a test changes the loaded value rather than the variable:
    setting the variable after the process booted configures nothing, which is
    also true of every other Lodge setting.
    """

    monkeypatch.setitem(settings.basemap_tile_templates, suffix, template)


def _unconfigure_template(monkeypatch: pytest.MonkeyPatch, suffix: str) -> None:
    monkeypatch.delitem(settings.basemap_tile_templates, suffix, raising=False)


@pytest.fixture(autouse=True)
def _configured_basemap(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment with a tile source, and caches that do not leak between
    tests: both tiers and the allowlist cache are process-global by design."""

    # Configured for the style the tests ask for, BY NAME. The unsuffixed
    # variable is cleared so a style with no template of its own cannot be
    # answered from it: that substitution is the bug these tests pin.
    _configure_template(monkeypatch, "DARK", _TEMPLATE)
    _unconfigure_template(monkeypatch, "")
    allowlist_cache.clear()
    basemap_module._memory_cache.clear()
    basemap_module._missing_tiles.clear()
    basemap_module._memory_cache_bytes = 0
    yield
    allowlist_cache.clear()
    basemap_module._memory_cache.clear()
    basemap_module._missing_tiles.clear()
    basemap_module._memory_cache_bytes = 0


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> _FakeStorage:
    fake = _FakeStorage()
    monkeypatch.setattr(basemap_module, "_tile_cache_backend", lambda: fake)
    return fake


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> _Upstream:
    fetch = _Upstream()
    monkeypatch.setattr(basemap_module, "fetch_public_url", fetch)
    return fetch


def _allow_host(db_session: Session, project: Project, *hosts: str) -> None:
    project.egress_allowed_hosts = list(hosts)
    db_session.add(project)
    db_session.commit()


def _source(template: str = _TEMPLATE) -> str:
    """The token the pane would have been handed for this template."""

    return basemap_module._source_token(template)


def _config(client: TestClient, project: Project, *, style: str = "dark"):
    return client.get(f"/api/network/basemap/{project.id}/{style}/config")


def _tile(
    client: TestClient,
    project: Project,
    *,
    z: int = 4,
    x: int = 3,
    y: int = 2,
    style: str = "dark",
    source: str | None = None,
    headers: dict[str, str] | None = None,
):
    return client.get(
        f"/api/network/basemap/{project.id}/{style}/{source or _source()}/{z}/{x}/{y}.png",
        headers=headers,
    )


def test_deployment_basemap_does_not_require_project_allowlist(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project, "maps.somewhere-else.example")

    response = _tile(admin_client, project)

    assert response.status_code == 200
    assert upstream.urls == ["https://tiles.example.com/4/3/2.png"]


def test_an_empty_project_allowlist_still_serves_the_deployment_basemap(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project)

    assert _tile(admin_client, project).status_code == 200
    assert upstream.urls == ["https://tiles.example.com/4/3/2.png"]


def test_a_response_that_is_not_an_image_is_not_served(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    # An image by any prefix test, a scriptable document by every other
    # measure, and it would be served from this API's own origin.
    monkeypatch.setattr(
        basemap_module,
        "fetch_public_url",
        _Upstream(body=b"<svg onload='alert(1)'/>", content_type="image/svg+xml"),
    )

    response = _tile(admin_client, project)

    assert response.status_code == 502
    assert "image" in response.json()["detail"]
    # And nothing about it reached the cache.
    assert storage.puts == 0


def test_a_tile_outside_the_grid_is_refused_before_any_work(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project, _HOST)

    # Zoom 2 is a 4x4 grid, so 99/99 names no tile.
    assert _tile(admin_client, project, z=2, x=99, y=99).status_code == 422
    # Zoom 19 is past the level the proxy serves at all.
    assert _tile(admin_client, project, z=19, x=0, y=0).status_code == 422
    # And a style id that could escape its path segment.
    assert _tile(admin_client, project, style="Dark").status_code == 422

    assert upstream.urls == []
    assert storage.gets == 0


def test_a_tile_already_held_is_not_fetched_again(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project, _HOST)

    first = _tile(admin_client, project)
    assert first.status_code == 200
    assert first.content == _TILE
    assert upstream.urls == ["https://tiles.example.com/4/3/2.png"]

    second = _tile(admin_client, project)

    assert second.status_code == 200
    assert second.content == _TILE
    assert second.headers["ETag"] == first.headers["ETag"]
    # The point of the cache: one upstream fetch, however many times the pane
    # asks. The second answer also never reaches the durable tier, which is
    # commonly remote object storage and was costing most of a second per tile.
    assert upstream.urls == ["https://tiles.example.com/4/3/2.png"]
    assert storage.gets == 1

    # And a caller that already holds it is answered with a header.
    revalidated = _tile(
        admin_client,
        project,
        headers={"If-None-Match": first.headers["ETag"]},
    )
    assert revalidated.status_code == 304
    assert revalidated.content == b""


def test_a_deployment_with_no_tile_source_says_so(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The default, and not an error: the pane draws a graticule instead of
    # quietly calling out to a public tile host.
    _allow_host(db_session, project, _HOST)
    _unconfigure_template(monkeypatch, "DARK")

    assert _tile(admin_client, project).status_code == 409
    assert upstream.urls == []


def test_a_tile_the_source_does_not_have_is_not_asked_for_twice(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    refusing = _RefusingUpstream(404)
    monkeypatch.setattr(basemap_module, "fetch_public_url", refusing)

    first = _tile(admin_client, project)

    assert first.status_code == 404
    # And the browser is told to stop asking too, for as long as the proxy
    # remembers the miss.
    assert "max-age=600" in first.headers["Cache-Control"]

    second = _tile(admin_client, project)

    assert second.status_code == 404
    # The point: a hole in the source's coverage costs one fetch, not one per
    # pan, so it stops competing with the tiles that do exist.
    assert refusing.urls == ["https://tiles.example.com/4/3/2.png"]


def test_a_source_that_is_merely_busy_is_asked_again(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    # 429 is the source saying "not now", not "never". Remembering it would
    # turn a momentary slow-down into ten minutes of missing map.
    busy = _RefusingUpstream(429)
    monkeypatch.setattr(basemap_module, "fetch_public_url", busy)

    assert _tile(admin_client, project).status_code == 502
    assert _tile(admin_client, project).status_code == 502

    assert len(busy.urls) == 2


def test_a_tile_fetch_identifies_itself_and_reuses_the_connection(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    # A tile host whose usage policy requires identification blocks the
    # unidentified parallel client first, and a fresh TLS handshake per tile is
    # most of the latency an analyst sees while a zoom stays blurry.
    _allow_host(db_session, project, _HOST)

    assert _tile(admin_client, project).status_code == 200

    call = upstream.calls[0]
    assert call["headers"]["User-Agent"] == basemap_module.BASEMAP_USER_AGENT
    assert call["reuse_connections"] is True


def test_another_project_cannot_be_read_through_the_path(
    admin_client: TestClient,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    # The project segment is what the role proof and additive project policy are
    # resolved from, so a project the caller is not a member of has to fail closed.
    response = admin_client.get(
        f"/api/network/basemap/{uuid.uuid4()}/dark/{_source()}/4/3/2.png",
    )

    assert response.status_code in (403, 404)
    assert upstream.urls == []


def test_the_pane_is_told_which_source_to_draw_before_it_asks_for_a_tile(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project, _HOST)

    response = _config(admin_client, project)

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "style": "dark",
        "source": _source(),
        "reason": None,
        "detail": None,
        # Imagery, not elevation: the pane is told there is nothing to decode.
        "encoding": None,
        # Undeclared, so the source is assumed to go as deep as the proxy will
        # serve and to use the tile size a slippy scheme means by default.
        "max_zoom": basemap_module.MAX_BASEMAP_ZOOM,
        "tile_size": 256,
        # A plain tile pyramid, not a MapLibre style document. The field is how
        # the pane tells the two configurations apart before it asks for
        # anything: with it, it loads a document that names its own sources.
        "style_document": None,
    }
    # And it is never cached: this is the response that tells a client its
    # week-old tiles belong to a source that is gone.
    assert response.headers["Cache-Control"] == "no-store"
    # Naming the source costs no upstream traffic.
    assert upstream.urls == []


def test_the_source_token_the_pane_is_given_is_the_one_the_cache_is_keyed_on(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The whole point of one token: the browser caches under the tile URL and
    # the proxy caches under the slot identity, and if those two disagreed
    # about which source a byte came from the disagreement would surface as a
    # tile from the wrong generation.
    _allow_host(db_session, project, _HOST)

    async def finish_cache_writes() -> None:
        await asyncio.gather(*basemap_module._pending_durable_writes)

    # The durable write outlives the response, so the request needs an event
    # loop that is still running when the write lands.
    with start_blocking_portal() as portal:
        monkeypatch.setattr(admin_client, "portal", portal)
        token = _config(admin_client, project).json()["source"]
        assert _tile(admin_client, project, source=token).status_code == 200
        portal.call(finish_cache_writes)

    blob = next(iter(storage.blobs.values()))
    assert token.encode() in blob


def test_a_deployment_with_no_source_is_a_reason_not_an_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The pane draws a graticule and says why, which it can now do before
    # issuing a screenful of tile requests that would all be refused.
    _allow_host(db_session, project, _HOST)
    _unconfigure_template(monkeypatch, "DARK")

    body = _config(admin_client, project).json()

    assert body["source"] is None
    assert body["reason"] == "not_configured"


def test_a_style_with_no_template_of_its_own_refuses_rather_than_substituting(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The failure this refusal replaces.

    The generic variable used to answer for every style name, so a deployment
    holding one dark tile set served those tiles under the style called
    "light", and served both styles the SAME source token. The pane then
    composited one tile set toward two opposite targets and produced a flat
    grey slab in one of them. A style names a tile set; a tile set that does
    not exist is a refusal that says so.
    """

    _allow_host(db_session, project, _HOST)
    _configure_template(monkeypatch, "", _TEMPLATE)

    body = _config(admin_client, project, style="light").json()

    assert body["source"] is None
    assert body["reason"] == "not_configured"
    # Names the style, because "no basemap is configured" would send an
    # operator looking at a deployment that IS configured, for another style.
    assert "light" in body["detail"]
    # And the tile route refuses the same way rather than serving the dark
    # deployment's tiles to a pane that asked for light ones.
    assert _tile(admin_client, project, style="light").status_code == 409
    assert upstream.urls == []


def test_two_configured_styles_are_two_sources(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two tile sets, two tokens, so the browser caches them under two sets of
    # URLs and a theme switch cannot serve one from the other's cached bytes.
    light_template = "https://other.example.com/{z}/{x}/{y}.png"
    _allow_host(db_session, project, _HOST, "other.example.com")
    _configure_template(monkeypatch, "LIGHT", light_template)

    dark = _config(admin_client, project, style="dark").json()["source"]
    light = _config(admin_client, project, style="light").json()["source"]

    assert dark == _source()
    assert light == _source(light_template)
    assert dark != light
    # A light tile asked for under the dark source's token is the stale-token
    # case, not a tile: the pane reloads its configuration.
    assert _tile(admin_client, project, style="light", source=dark).status_code == 410


def test_the_generic_variable_serves_the_style_named_default(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A deployment with one tile set still configures one variable. What it no
    # longer is is a catch-all standing in for every style a pane may name.
    _allow_host(db_session, project, _HOST)
    _configure_template(monkeypatch, "", _TEMPLATE)

    body = _config(admin_client, project, style="default").json()

    assert body["source"] == _source()
    assert body["reason"] is None
    assert _tile(admin_client, project, style="default").status_code == 200


def test_config_returns_a_token_without_project_basemap_configuration(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project, "maps.somewhere-else.example")

    body = _config(admin_client, project).json()

    assert body["source"] == _source()
    assert body["reason"] is None
    assert body["detail"] is None


def test_a_config_route_another_project_owns_is_refused(
    admin_client: TestClient,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    response = admin_client.get(f"/api/network/basemap/{uuid.uuid4()}/dark/config")

    assert response.status_code in (403, 404)


def test_changing_the_tile_source_changes_every_tile_url(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The patchwork this segment exists to make impossible.

    Tiles are cached by the browser for a week with no revalidation, so two
    sources sharing one URL means a client fills the gaps in one generation's
    cached tiles with bytes from the other. Two sources, two sets of URLs.
    """

    _allow_host(db_session, project, _HOST, "other.example.com")
    before = _config(admin_client, project).json()["source"]
    assert _tile(admin_client, project, source=before).status_code == 200

    other = "https://other.example.com/{z}/{x}/{y}.png"
    _configure_template(monkeypatch, "DARK", other)
    after = _config(admin_client, project).json()["source"]

    assert after != before
    assert _tile(admin_client, project, source=after).status_code == 200
    # Two distinct upstreams were fetched, so the second URL could not have
    # been answered from the first source's cache entry.
    assert upstream.urls == [
        "https://tiles.example.com/4/3/2.png",
        "https://other.example.com/4/3/2.png",
    ]


def test_a_tile_url_from_the_previous_source_is_refused_not_reused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A pane open across the change holds URLs naming the source that is gone.
    # Answering those with the NEW source's bytes would put two generations on
    # one screen under one set of addresses, which is precisely the failure the
    # token prevents; the pane reloads its configuration instead.
    _allow_host(db_session, project, _HOST, "other.example.com")
    stale = _config(admin_client, project).json()["source"]
    _configure_template(monkeypatch, "DARK", "https://other.example.com/{z}/{x}/{y}.png")

    response = _tile(admin_client, project, source=stale)

    assert response.status_code == 410
    assert upstream.urls == []


def test_a_malformed_source_token_is_refused_before_any_work(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    _allow_host(db_session, project, _HOST)

    assert _tile(admin_client, project, source="../../etc").status_code in (404, 422)
    assert _tile(admin_client, project, source="zzzzzzzzzzzzzzzz").status_code == 422

    assert upstream.urls == []
    assert storage.gets == 0


class _ObjectStoreWatch:
    """The general object store, which a tile has no business reaching.

    Every call recorded here is, on an Azure-backed deployment, a wide-area
    round trip: ~209 ms to read a tile that costs ~236 ms to refetch, and
    ~232 ms to write one back. It records rather than raises because both cache
    paths deliberately swallow their own failures into a refetch, so a raise
    would be absorbed and the regression would show up only as slowness.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def get(self, key: str) -> bytes:
        self.calls.append(("get", key))
        raise ObjectNotFoundError(key)

    def put(self, key: str, blob: bytes, content_type: str | None = None) -> None:
        self.calls.append(("put", key))


def _use_tile_cache(
    monkeypatch: pytest.MonkeyPatch,
    tier: str,
    root: object = "",
) -> None:
    monkeypatch.setattr(basemap_module.settings, "basemap_tile_cache_tier", tier)
    monkeypatch.setattr(basemap_module.settings, "basemap_tile_cache_root", str(root))
    basemap_module._disk_tile_cache.cache_clear()


def _cached_tile_files(root) -> list:
    return sorted(root.rglob("*.bin"))


def _wait_for_cached_tile_file(root) -> list:
    """The lower-tier write is deliberately off the request path, so it lands
    shortly AFTER the response. Poll rather than assume an ordering the route
    does not promise."""

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        files = _cached_tile_files(root)
        if files:
            return files
        time.sleep(0.02)
    return _cached_tile_files(root)


def test_a_cold_tile_never_touches_the_general_object_store(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    # Production configures Azure Blob for object storage. A tile that reads
    # and writes through it pays two wide-area round trips around a fetch that
    # is cheaper than either, ~98 times per zoom gesture. The tier below this
    # route is the replica's own disk, whatever the deployment stores documents
    # in, and this test is what says so.
    monkeypatch.setattr(basemap_module.settings, "object_storage_backend", "azure")
    object_store = _ObjectStoreWatch()
    monkeypatch.setattr(basemap_module, "get_object_storage", lambda: object_store)
    _use_tile_cache(monkeypatch, "disk", tmp_path)
    _allow_host(db_session, project, _HOST)

    first = _tile(admin_client, project)

    assert first.status_code == 200
    assert first.content == _TILE
    assert len(_wait_for_cached_tile_file(tmp_path)) == 1
    assert object_store.calls == []

    # A restart forgets the in-process tier. The tile comes back off local
    # disk, without a second fetch and without the object store.
    basemap_module._memory_cache.clear()
    basemap_module._memory_cache_bytes = 0

    second = _tile(admin_client, project)

    assert second.status_code == 200
    assert second.content == _TILE
    assert second.headers["ETag"] == first.headers["ETag"]
    assert upstream.urls == ["https://tiles.example.com/4/3/2.png"]
    assert object_store.calls == []


def test_the_fast_tier_is_what_an_unconfigured_deployment_gets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    # No deployment should have to know this route exists to get a fast map,
    # so the default is the correct tier and not the general object store.
    monkeypatch.setattr(basemap_module.settings, "object_storage_backend", "azure")
    monkeypatch.setattr(basemap_module, "get_object_storage", lambda: _ObjectStoreWatch())
    monkeypatch.setattr(basemap_module.settings, "storage_root", str(tmp_path))
    _use_tile_cache(monkeypatch, Settings().basemap_tile_cache_tier)

    backend = basemap_module._tile_cache_backend()

    assert isinstance(backend, LocalFilesystemBackend)
    # BESIDE the storage root, not inside it: this tree is scratch an operator
    # is meant to be able to delete, and nesting it under the object-storage
    # root puts it one ``rm -rf`` away from durable blobs.
    assert backend.root == (tmp_path.parent / "basemap-tile-cache").resolve()
    # Not world-readable: the keys under it name projects and viewports.
    assert (backend.root.stat().st_mode & 0o777) == 0o700


def test_a_replica_with_no_writable_disk_still_serves_tiles(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    # ``none`` is for a read-only container filesystem: the in-process tier
    # alone, and nothing written anywhere.
    object_store = _ObjectStoreWatch()
    monkeypatch.setattr(basemap_module, "get_object_storage", lambda: object_store)
    _use_tile_cache(monkeypatch, "none", tmp_path)
    _allow_host(db_session, project, _HOST)

    first = _tile(admin_client, project)
    second = _tile(admin_client, project)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.content == _TILE
    assert upstream.urls == ["https://tiles.example.com/4/3/2.png"]
    assert _cached_tile_files(tmp_path) == []
    assert object_store.calls == []


def test_a_deployment_that_asks_for_shared_storage_still_gets_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    # The opt-in exists for a replica with no writable disk at all. It is not
    # the default, and choosing it is choosing the latency it costs.
    fake = _FakeStorage()
    monkeypatch.setattr(basemap_module, "get_object_storage", lambda: fake)
    _use_tile_cache(monkeypatch, "object_storage", tmp_path)
    _allow_host(db_session, project, _HOST)

    response = _tile(admin_client, project)

    assert response.status_code == 200
    deadline = time.monotonic() + 5.0
    while fake.puts == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert fake.gets == 1
    assert fake.puts == 1
    assert _cached_tile_files(tmp_path) == []


def test_a_template_that_picks_its_host_per_request_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deployment policy can authorize only a fixed host.

    ``{s}`` was already refused, but ``{z}``/``{x}``/``{y}`` are substituted
    against the WHOLE template, authority included, so a template like
    ``https://tiles-{x}.example.com/...`` chose a different host per tile while
    passing a check written as though it could not.
    """

    _allow_host(db_session, project, _HOST)
    _configure_template(monkeypatch, "DARK", "https://tiles-{x}.example.com/{z}/{x}/{y}.png")

    body = _config(admin_client, project).json()

    assert body["source"] is None
    assert body["reason"] == "not_configured"
    assert "placeholder in its host" in body["detail"]
    assert _tile(admin_client, project).status_code == 409
    assert upstream.urls == []


def test_the_source_token_is_keyed_to_the_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every viewer is handed this token, and the template it names commonly
    carries a subscription key: an unkeyed digest of it would be an offline
    grind. HMAC under the deployment secret is the same identity with no
    such handle, and it still moves when the template does."""

    import hashlib

    monkeypatch.setattr(basemap_module.settings, "secret_key", "secret-one")
    first = basemap_module._source_token(_TEMPLATE)
    monkeypatch.setattr(basemap_module.settings, "secret_key", "secret-two")
    second = basemap_module._source_token(_TEMPLATE)

    assert first != second
    assert first != hashlib.sha256(_TEMPLATE.encode("utf-8")).hexdigest()[:16]
    # Still the shape the tile path and its regex are built around.
    assert basemap_module._SOURCE_TOKEN_RE.match(first)
    assert basemap_module._source_token(_TEMPLATE) == second


def test_a_dropped_durable_write_does_not_frame_the_tile_it_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Framing copies the whole tile, so it happens past the guards.

    Doing it at the call site paid a copy of every tile in a zoom storm only to
    discard it when the in-flight cap was hit, which is exactly when the
    process is under the most memory pressure.
    """

    framed: list[str] = []
    monkeypatch.setattr(
        basemap_module,
        "_encode_cache_blob",
        lambda identity, etag, payload: framed.append(identity) or b"",
    )
    monkeypatch.setattr(basemap_module, "_tile_cache_backend", lambda: None)

    basemap_module._schedule_durable_write("slot", "identity", "etag", _TILE, "image/png")

    assert framed == []


# ---------------------------------------------------------------------------
# Vector tiles and elevation
# ---------------------------------------------------------------------------
#
# The pyramid is the same and every guard above is shared, so what these pin is
# the small set of facts that are NOT shared: which content types each payload
# class accepts, which media type it returns, that the two classes cannot be
# served out of each other's cache slots, and that a style whose bytes are
# measurements rather than a picture refuses until an operator says how those
# measurements are packed.

_VECTOR_TEMPLATE = "https://vector.example.com/{z}/{x}/{y}.pbf"
_VECTOR_HOST = "vector.example.com"
_TERRAIN_TEMPLATE = "https://elevation.example.com/{z}/{x}/{y}.png"
_TERRAIN_HOST = "elevation.example.com"
# A Mapbox Vector Tile is a protobuf. Nothing here decodes it, so these are
# only bytes that are not a PNG.
_MVT = b"\x1a\x25\x78\x02\x0a\x05roads"


def _vector_tile(
    client: TestClient,
    project: Project,
    *,
    z: int = 4,
    x: int = 3,
    y: int = 2,
    style: str = "vector",
    source: str | None = None,
):
    return client.get(
        f"/api/network/basemap/{project.id}/{style}/"
        f"{source or _source(_VECTOR_TEMPLATE)}/{z}/{x}/{y}.pbf"
    )


def test_a_vector_tile_is_served_as_a_vector_tile(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
) -> None:
    """The whole reason this route exists.

    A raster basemap bakes its labels into the image, so a pitched camera lays
    that text flat on the ground and smears it toward the horizon. Vector
    geometry lets the client draw labels in screen space instead, and it can
    only do that if the proxy relays the protobuf as a protobuf.
    """

    _configure_template(monkeypatch, "VECTOR", _VECTOR_TEMPLATE)
    _allow_host(db_session, project, _VECTOR_HOST)
    upstream = _Upstream(body=_MVT, content_type="application/x-protobuf")
    monkeypatch.setattr(basemap_module, "fetch_public_url", upstream)

    response = _vector_tile(admin_client, project)

    assert response.status_code == 200
    assert response.content == _MVT
    assert response.headers["content-type"].startswith("application/vnd.mapbox-vector-tile")
    # Served from this API's own origin, so the declared type has to be the
    # only type any browser considers.
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert upstream.urls == ["https://vector.example.com/4/3/2.pbf"]


def test_the_registered_vector_content_type_is_accepted_too(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
) -> None:
    """One format, two spellings in the wild.

    Most tile servers send ``application/x-protobuf``; the registered type is
    ``application/vnd.mapbox-vector-tile``. Accepting only one of them would
    make half the sources in existence look like a broken basemap.
    """

    _configure_template(monkeypatch, "VECTOR", _VECTOR_TEMPLATE)
    _allow_host(db_session, project, _VECTOR_HOST)
    monkeypatch.setattr(
        basemap_module,
        "fetch_public_url",
        _Upstream(body=_MVT, content_type="application/vnd.mapbox-vector-tile"),
    )

    assert _vector_tile(admin_client, project).status_code == 200


def test_a_source_that_answers_a_vector_request_with_an_image_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
) -> None:
    """A misconfigured template must not be relabelled on the way out.

    Serving a PNG under ``application/vnd.mapbox-vector-tile`` from this API's
    origin would be the proxy asserting something about third-party bytes that
    it never checked, which is the same failure the image route's own
    content-type test exists for.
    """

    _configure_template(monkeypatch, "VECTOR", _VECTOR_TEMPLATE)
    _allow_host(db_session, project, _VECTOR_HOST)
    monkeypatch.setattr(
        basemap_module,
        "fetch_public_url",
        _Upstream(body=_TILE, content_type="image/png"),
    )

    response = _vector_tile(admin_client, project)

    assert response.status_code == 502
    assert "not a vector tile" in response.json()["detail"]


def test_a_source_that_answers_an_image_request_with_a_protobuf_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
) -> None:
    """And the same rule in the other direction, so neither class is the loose
    one that accepts whatever arrives."""

    _allow_host(db_session, project, _HOST)
    monkeypatch.setattr(
        basemap_module,
        "fetch_public_url",
        _Upstream(body=_MVT, content_type="application/x-protobuf"),
    )

    response = _tile(admin_client, project)

    assert response.status_code == 502
    assert "not a raster tile" in response.json()["detail"]


def test_a_vector_request_is_not_answered_from_an_image_request_s_cache_slot(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
) -> None:
    """The payload class is part of the cache identity, not just of the route.

    Both routes reach the same ``(source token, z, x, y)``. Without the class in
    the identity, whichever asked first would fill the slot and the other would
    be served those bytes under its own media type -- a PNG relayed as a vector
    tile, or the reverse, with no fetch and therefore no content-type check to
    catch it.
    """

    # One template, reachable under both extensions, which is the arrangement
    # that makes the collision possible at all.
    _configure_template(monkeypatch, "DARK", _VECTOR_TEMPLATE)
    _allow_host(db_session, project, _VECTOR_HOST)
    monkeypatch.setattr(
        basemap_module,
        "fetch_public_url",
        _Upstream(body=_TILE, content_type="image/png"),
    )
    token = _source(_VECTOR_TEMPLATE)
    assert _tile(admin_client, project, source=token).status_code == 200

    # Now the vector route, for the same coordinate under the same token. It
    # must miss, fetch, and be refused on the content type it gets back rather
    # than served the cached PNG.
    monkeypatch.setattr(
        basemap_module,
        "fetch_public_url",
        _Upstream(body=_TILE, content_type="image/png"),
    )
    response = _vector_tile(admin_client, project, style="dark", source=token)

    assert response.status_code == 502
    assert "not a vector tile" in response.json()["detail"]


def test_elevation_without_a_declared_encoding_is_not_configured(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    """Terrain-RGB and Terrarium are both 8-bit RGB PNGs.

    Decoding one with the other's formula does not fail -- it renders hills
    where there are none and puts a coastline in the wrong place, with numbers
    a viewer has no reason to distrust. So a terrain template with no declared
    encoding is a refusal that names the variable, not a default.
    """

    _configure_template(monkeypatch, "TERRAIN", _TERRAIN_TEMPLATE)
    monkeypatch.delitem(settings.basemap_tile_encodings, "TERRAIN", raising=False)
    _allow_host(db_session, project, _TERRAIN_HOST)

    body = _config(admin_client, project, style="terrain").json()

    assert body["source"] is None
    assert body["reason"] == "not_configured"
    assert body["encoding"] is None
    assert "LODGE_BASEMAP_TILE_ENCODING_TERRAIN" in body["detail"]
    # And no tile is served under that style either, so a client that ignored
    # the configuration cannot decode bytes nobody described.
    assert _tile(admin_client, project, style="terrain").status_code == 409
    assert upstream.urls == []


def test_the_declared_elevation_encoding_reaches_the_pane(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    """The one fact the tile bytes cannot carry, answered once per pane."""

    _configure_template(monkeypatch, "TERRAIN", _TERRAIN_TEMPLATE)
    monkeypatch.setitem(settings.basemap_tile_encodings, "TERRAIN", "terrarium")
    monkeypatch.setitem(settings.basemap_tile_max_zooms, "TERRAIN", 15)
    monkeypatch.setitem(settings.basemap_tile_sizes, "TERRAIN", 512)
    _allow_host(db_session, project, _TERRAIN_HOST)

    body = _config(admin_client, project, style="terrain").json()

    assert body["source"] == _source(_TERRAIN_TEMPLATE)
    assert body["encoding"] == "terrarium"
    assert body["max_zoom"] == 15
    assert body["tile_size"] == 512


def test_a_level_the_source_does_not_have_is_never_fetched(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    upstream: _Upstream,
) -> None:
    """Elevation sets stop well short of the proxy's ceiling.

    Letting those requests through spends a fetch slot and a rate-limit token
    per tile only to be told 404 by the source, and a pane pushed one level past
    a terrain set asks for a whole screenful of them at once.
    """

    _configure_template(monkeypatch, "TERRAIN", _TERRAIN_TEMPLATE)
    monkeypatch.setitem(settings.basemap_tile_encodings, "TERRAIN", "terrarium")
    monkeypatch.setitem(settings.basemap_tile_max_zooms, "TERRAIN", 12)
    _allow_host(db_session, project, _TERRAIN_HOST)

    deep = _tile(
        admin_client,
        project,
        style="terrain",
        source=_source(_TERRAIN_TEMPLATE),
        z=13,
        x=0,
        y=0,
    )

    assert deep.status_code == 404
    # Told to the browser as well, so a pan does not re-ask for every tile of a
    # level that will never exist.
    assert "max-age" in deep.headers["Cache-Control"]
    assert upstream.urls == []

    # The last level it DOES have is served normally.
    assert (
        _tile(
            admin_client,
            project,
            style="terrain",
            source=_source(_TERRAIN_TEMPLATE),
            z=12,
            x=0,
            y=0,
        ).status_code
        == 200
    )
