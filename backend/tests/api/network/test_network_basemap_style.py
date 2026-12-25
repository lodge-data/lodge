"""The MapLibre style proxy, at the route boundary.

A style document is the one payload on this route family whose CONTENTS decide
the next request: it names the tile pyramids, the font ranges and the icon
sheet, and handed to a browser unchanged it turns one proxied request into a
dozen direct ones to a tile host. So the cases that matter here are the
escapes -- a source on another host, a remainder that would rebuild into
another authority, a TileJSON that would otherwise be parsed in the browser --
plus the
ordinary safeguards the tile tests already pin for their own route: a stale
source token, an unconfigured deployment and a cached object served without a
second fetch. The fixed deployment host is automatically authorized; customer
projects do not configure Lodge's own map infrastructure.

The invariant every one of them protects is one sentence: after these routes
answer, nothing the browser would FETCH names a tile host.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from lodge_egress import UpstreamStatusError
from sqlmodel import Session

from backend.api.network import basemap as basemap_module
from backend.config import settings
from backend.core.sandbox.basemap_egress import allowlist_cache
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import ObjectNotFoundError

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_STYLE_URL = "https://tiles.example.com/styles/bright/style.json"
_HOST = "tiles.example.com"
_STYLE = "maplibre"
_SUFFIX = "MAPLIBRE"
_PNG = b"\x89PNG\r\n\x1a\n" + bytes(32)
_PBF = b"\x1a" + bytes(64)


def _style_document() -> bytes:
    return json.dumps(
        {
            "version": 8,
            "glyphs": f"https://{_HOST}/styles/bright/fonts/{{fontstack}}/{{range}}.pbf",
            "sprite": f"https://{_HOST}/styles/bright/sprite",
            "sources": {
                "osm": {
                    "type": "vector",
                    "tiles": [f"https://{_HOST}/styles/bright/data/{{z}}/{{x}}/{{y}}.pbf"],
                },
                "elsewhere": {
                    "type": "raster",
                    "tiles": ["https://evil.example/{z}/{x}/{y}.png"],
                },
            },
            "layers": [
                {"id": "buildings", "source": "osm", "type": "fill-extrusion"},
                {"id": "leak", "source": "elsewhere", "type": "raster"},
            ],
        }
    ).encode()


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
def _configured_style(monkeypatch: pytest.MonkeyPatch):
    """A deployment with one document-configured style, and no leaked caches.

    The style URLs are a validated settings field read from the environment at
    config load, so a test changes the LOADED value: setting the variable after
    the process booted configures nothing, which is true of every Lodge
    setting.
    """

    monkeypatch.setitem(settings.basemap_style_urls, _SUFFIX, _STYLE_URL)
    monkeypatch.delitem(settings.basemap_tile_templates, _SUFFIX, raising=False)
    _reset_caches()
    yield
    _reset_caches()


def _reset_caches() -> None:
    allowlist_cache.clear()
    basemap_module._memory_cache.clear()
    basemap_module._missing_tiles.clear()
    basemap_module._memory_cache_bytes = 0


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> _FakeStorage:
    fake = _FakeStorage()
    monkeypatch.setattr(basemap_module, "_tile_cache_backend", lambda: fake)
    return fake


def _upstream(monkeypatch: pytest.MonkeyPatch, body: bytes, content_type: str) -> _Upstream:
    fetch = _Upstream(body, content_type)
    monkeypatch.setattr(basemap_module, "fetch_public_url", fetch)
    return fetch


def _allow_host(db_session: Session, project: Project, *hosts: str) -> None:
    project.egress_allowed_hosts = list(hosts)
    db_session.add(project)
    db_session.commit()


def _source() -> str:
    return basemap_module._source_token(_STYLE_URL)


def _base(project: Project, source: str | None = None) -> str:
    return f"/api/network/basemap/{project.id}/{_STYLE}/{source or _source()}"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_the_style_catalog_names_every_drawable_style_and_nothing_else(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch, project: Project
) -> None:
    """Names only: which cartography a pane may choose from, never where it lives."""
    monkeypatch.setitem(
        settings.basemap_style_urls, "FIORD", "https://tiles.example.com/styles/fiord"
    )
    monkeypatch.setitem(
        settings.basemap_tile_templates,
        "SATELLITE_2024",
        "https://tiles.example.com/{z}/{x}/{y}.png",
    )
    monkeypatch.setitem(
        settings.basemap_tile_templates, "TERRAIN", "https://tiles.example.com/dem/{z}/{x}/{y}.png"
    )

    response = admin_client.get(f"/api/network/basemap/{project.id}/styles")

    assert response.status_code == 200, response.text
    body = response.json()
    assert {_STYLE, "fiord"} <= set(body["styles"])
    # A tile template is not cartography; the elevation source is not a ground.
    assert not {"satellite-2024", "terrain"} & set(body["styles"])
    assert _HOST not in response.text
    assert response.headers["Cache-Control"] == "no-store"


def test_config_names_the_style_document_and_its_source(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _allow_host(db_session, project, _HOST)

    response = admin_client.get(f"/api/network/basemap/{project.id}/{_STYLE}/config")

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == _source()
    assert body["reason"] is None
    # The remainder that addresses the document through the proxy, so the pane
    # never has to know where the style actually lives.
    assert body["style_document"] == "styles/bright/style.json"
    assert response.headers["Cache-Control"] == "no-store"
    # Which third party a deployment draws from is topology, and this response
    # is readable by anyone who passes ``viewer``.
    assert _HOST not in response.text


def test_config_reports_a_style_configured_both_ways_rather_than_picking_one(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The two carry different tile URLs under one style name and one /config
    response, so whichever lost would still be reachable through half the
    routes. The operator is told to unset one."""

    _allow_host(db_session, project, _HOST)
    monkeypatch.setitem(
        settings.basemap_tile_templates, _SUFFIX, "https://tiles.example.com/{z}/{x}/{y}.png"
    )

    body = admin_client.get(f"/api/network/basemap/{project.id}/{_STYLE}/config").json()

    assert body["reason"] == "not_configured"
    assert "LODGE_BASEMAP_STYLE_URL_MAPLIBRE" in body["detail"]
    assert "LODGE_BASEMAP_TILE_TEMPLATE_MAPLIBRE" in body["detail"]


def test_config_of_a_template_style_still_reports_no_style_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The plain tile pyramid is what this route family has always served and
    remains the default; the new field is how a pane tells the two apart."""

    _allow_host(db_session, project, _HOST)
    monkeypatch.delitem(settings.basemap_style_urls, _SUFFIX, raising=False)
    monkeypatch.setitem(
        settings.basemap_tile_templates, _SUFFIX, f"https://{_HOST}/{{z}}/{{x}}/{{y}}.png"
    )

    body = admin_client.get(f"/api/network/basemap/{project.id}/{_STYLE}/config").json()

    assert body["style_document"] is None
    assert body["source"] is not None


def test_configured_style_does_not_require_project_allowlist(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _allow_host(db_session, project, "tiles.somewhere-else.example")

    body = admin_client.get(f"/api/network/basemap/{project.id}/{_STYLE}/config").json()

    assert body["reason"] is None
    assert body["style_document"] == "styles/bright/style.json"


# ---------------------------------------------------------------------------
# The rewriting
# ---------------------------------------------------------------------------


def test_the_style_document_addresses_every_asset_through_this_proxy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _style_document(), "application/json")

    response = admin_client.get(f"{_base(project)}/style/styles/bright/style.json")

    assert response.status_code == 200
    document = response.json()
    base = _base(project)
    assert document["glyphs"] == f"{base}/glyphs/styles/bright/fonts/{{fontstack}}/{{range}}.pbf"
    assert document["sprite"] == f"{base}/sprite/styles/bright/sprite"
    assert document["sources"]["osm"]["tiles"] == [
        f"{base}/tiles/styles/bright/data/{{z}}/{{x}}/{{y}}.pbf"
    ]
    # The source on another host is dropped, and so is the layer that used it:
    # MapLibre rejects a style whose layer names an absent source and renders
    # nothing at all.
    assert "elsewhere" not in document["sources"]
    assert [layer["id"] for layer in document["layers"]] == ["buildings"]
    # The invariant, stated over the whole response body.
    assert _HOST not in response.text
    assert "evil.example" not in response.text
    assert "https://" not in response.text
    assert fetch.urls == [_STYLE_URL]


def test_a_tilejson_is_fetched_and_rewritten_rather_than_relayed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Relayed, the browser would read the upstream templates out of it and
    fetch every tile straight from the host, and rewriting the style would have
    bought nothing."""

    _allow_host(db_session, project, _HOST)
    tilejson = json.dumps(
        {
            "tilejson": "2.2.0",
            "tiles": [f"https://{_HOST}/styles/bright/data/{{z}}/{{x}}/{{y}}.pbf"],
        }
    ).encode()
    fetch = _upstream(monkeypatch, tilejson, "application/json")

    response = admin_client.get(f"{_base(project)}/tilejson/styles/bright/data.json")

    assert response.status_code == 200
    assert response.json()["tiles"] == [
        f"{_base(project)}/tiles/styles/bright/data/{{z}}/{{x}}/{{y}}.pbf"
    ]
    assert fetch.urls == ["https://tiles.example.com/styles/bright/data.json"]
    assert _HOST not in response.text


def test_a_style_whose_every_source_was_refused_is_a_failure_not_an_empty_map(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The failure with no symptom. Dropping a refused URL is right for one icon
    and catastrophic for all of them: the result is still a VALID style
    document, so it would be answered 200, MapLibre would load it happily and
    draw nothing, and the only trace would be a log line nobody is reading.

    The likeliest cause is not an attack. It is a real style's layout differing
    from what this proxy assumed, which is exactly what has to fail loudly the
    first time a deployment points at a live host."""

    _allow_host(db_session, project, _HOST)
    document = json.dumps(
        {
            "version": 8,
            "sources": {
                "osm": {"type": "vector", "tiles": ["https://evil.example/{z}/{x}/{y}.pbf"]}
            },
            "layers": [{"id": "buildings", "source": "osm", "type": "fill-extrusion"}],
        }
    ).encode()
    _upstream(monkeypatch, document, "application/json")

    response = admin_client.get(f"{_base(project)}/style/styles/bright/style.json")

    assert response.status_code == 502
    # Generic on the wire: the refusal reasons name upstream paths, which is
    # topology. The operator reads them in the log.
    assert "evil.example" not in response.text


def test_a_tilejson_left_with_no_templates_is_refused_the_same_way(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A source pointing at a TileJSON with nothing servable in it is a source
    MapLibre will try to read and fail on, so it is answered as the upstream
    failure it is rather than as an empty success."""

    _allow_host(db_session, project, _HOST)
    tilejson = json.dumps(
        {"tilejson": "2.2.0", "tiles": ["https://evil.example/{z}/{x}/{y}.pbf"]}
    ).encode()
    _upstream(monkeypatch, tilejson, "application/json")

    response = admin_client.get(f"{_base(project)}/tilejson/styles/bright/data.json")

    assert response.status_code == 502


def test_a_style_that_is_not_json_is_refused(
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
    _upstream(monkeypatch, _style_document(), "text/html")

    assert admin_client.get(f"{_base(project)}/style/styles/bright/style.json").status_code == 502


# ---------------------------------------------------------------------------
# The assets a style names
# ---------------------------------------------------------------------------


def test_a_glyph_range_is_proxied_as_a_protobuf_and_cached(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A font range is a protobuf but NOT a vector tile, and serving it under
    the tile media type would be this proxy asserting something about bytes it
    did not check."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _PBF, "application/x-protobuf")

    path = f"{_base(project)}/glyphs/styles/bright/fonts/Noto Sans Regular/0-255.pbf"
    first = admin_client.get(path)
    second = admin_client.get(path)

    assert first.status_code == 200
    assert first.content == _PBF
    assert first.headers["content-type"].startswith("application/x-protobuf")
    assert first.headers["X-Content-Type-Options"] == "nosniff"
    # The font stack's spaces are encoded on the way upstream and nowhere else.
    assert fetch.urls == [
        "https://tiles.example.com/styles/bright/fonts/Noto%20Sans%20Regular/0-255.pbf"
    ]
    # Served from cache the second time: a map draws dozens of ranges per
    # viewport and the ones already held must not be refetched.
    assert second.status_code == 200
    assert len(fetch.urls) == 1


@pytest.mark.parametrize(
    ("path", "content_type", "body", "expected"),
    [
        (
            "sprite/styles/bright/sprite.json",
            "application/json",
            b'{"icon":{}}',
            "application/json",
        ),
        ("sprite/styles/bright/sprite.png", "image/png", _PNG, "image/png"),
        (
            "sprite/styles/bright/sprite@2x.json",
            "application/json",
            b'{"icon":{}}',
            "application/json",
        ),
        ("sprite/styles/bright/sprite@2x.png", "image/png", _PNG, "image/png"),
    ],
    ids=["index", "sheet", "at-2x-index", "at-2x-sheet"],
)
def test_a_sprite_is_proxied_in_both_of_its_spellings(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    content_type: str,
    body: bytes,
    expected: str,
) -> None:
    """MapLibre appends ``.json``, ``.png`` and the ``@2x`` marker to the
    sprite value itself, so all four spellings arrive here and the ``@`` has to
    survive the trip upstream."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, body, content_type)

    response = admin_client.get(f"{_base(project)}/{path}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(expected)
    assert fetch.urls == [f"https://tiles.example.com/{path.split('/', 1)[1]}"]


def test_a_vector_tile_of_a_style_source_is_proxied(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _PBF, "application/x-protobuf")

    response = admin_client.get(f"{_base(project)}/tiles/styles/bright/data/14/8192/5461.pbf")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.mapbox-vector-tile")
    assert fetch.urls == ["https://tiles.example.com/styles/bright/data/14/8192/5461.pbf"]


@pytest.mark.parametrize(
    "path",
    [
        "tiles/styles/bright/data/14/99999999/1.pbf",
        "tiles/styles/bright/data/23/1/1.pbf",
        "tiles/styles/bright/data/x/y/z.pbf",
    ],
    ids=["outside-the-grid", "past-the-ceiling", "not-coordinates"],
)
def test_a_tile_outside_the_pyramid_is_refused_before_the_fetch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    """The coordinates are the last three segments of a path the CLIENT
    expanded, and an unchecked coordinate is an unbounded fetch surface: a z=20
    pyramid is roughly a trillion tiles."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _PBF, "application/x-protobuf")

    response = admin_client.get(f"{_base(project)}/{path}")

    assert response.status_code == 422
    # Refused before the fetch. A proxy that reaches out and then discards the
    # answer has already made the request the guard forbids.
    assert fetch.urls == []


@pytest.mark.parametrize(
    ("kind", "path", "body", "content_type"),
    [
        ("tiles", "%2e%2e/%2e%2e/other/14/8192/5461.pbf", _PBF, "application/x-protobuf"),
        ("glyphs", "%2e%2e/%2e%2e/other/fonts/A/0-255.pbf", _PBF, "application/x-protobuf"),
        ("sprite", "%2e%2e/%2e%2e/other/sprite.png", _PNG, "image/png"),
    ],
    ids=["tiles", "glyphs", "sprite"],
)
def test_a_traversal_cannot_reach_a_host_the_project_never_allowed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    path: str,
    body: bytes,
    content_type: str,
) -> None:
    """The pin is the HOST, not a directory, so a ``..`` chain is not an escape
    -- it collapses to a path on the one deployment-configured host, which is
    where every real style keeps its fonts and tiles
    anyway. What must never happen, and is what this pins, is a remainder that
    rebuilds into a different authority.

    Percent-encoded on purpose: an HTTP client collapses a literal ``../`` out
    of the path before the request is sent, so a test written with bare dots
    exercises the client's normaliser and never reaches the server's.
    """

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, body, content_type)

    response = admin_client.get(f"{_base(project)}/{kind}/{path}")

    assert response.status_code == 200
    assert len(fetch.urls) == 1
    assert fetch.urls[0].startswith(f"https://{_HOST}/")
    # Collapsed, and still on the allowlisted host rather than above it.
    assert ".." not in fetch.urls[0]


@pytest.mark.parametrize(
    "remainder",
    ["%2f%2fevil.example/x.pbf", "%2e%2e%2f%2e%2e%2f%2f%2fevil.example/x.pbf"],
    ids=["authority-shaped", "traversal-into-authority"],
)
def test_a_remainder_that_would_rebuild_another_authority_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    remainder: str,
) -> None:
    """A remainder beginning ``//`` rebuilds into a URL naming a DIFFERENT host
    while looking like a path. It is the one traversal shape that still matters
    once the pin is the host."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _PBF, "application/x-protobuf")

    response = admin_client.get(f"{_base(project)}/tiles/{remainder}")

    assert response.status_code == 422
    assert fetch.urls == []


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("tiles", "manifest.yaml"),
        ("glyphs", "fonts/0-255.json"),
        ("sprite", "sprite.svg"),
        ("style", "style.pbf"),
    ],
    ids=["tile", "glyph", "sprite", "style"],
)
def test_a_path_with_an_unlisted_suffix_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    path: str,
) -> None:
    """The host pin bounds WHICH host may be read; the suffix allowlist bounds
    which files on it, so a style hosted beside a deployment manifest cannot be
    used to read that manifest."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _PBF, "application/x-protobuf")

    response = admin_client.get(f"{_base(project)}/{kind}/{path}")

    assert response.status_code == 422
    assert fetch.urls == []


@pytest.mark.parametrize(
    "path",
    [
        "styles/bright/fonts/Noto/latest.pbf",
        "styles/bright/fonts/Noto/0-255-256.pbf",
        f"styles/bright/fonts/{'A' * 300}/0-255.pbf",
        "styles/bright/fonts/" + ",".join(f"Font{n}" for n in range(20)) + "/0-255.pbf",
    ],
    ids=["range-is-not-a-window", "range-has-three-parts", "stack-too-long", "too-many-fonts"],
)
def test_a_glyph_request_outside_its_bounds_is_refused_before_the_fetch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    """Both halves arrive from the CLIENT, which expanded them out of the
    template this proxy emitted and may write anything there instead. The range
    check is what stops the .pbf suffix from being a licence to name an
    arbitrary file, and the stack bounds keep a caller from choosing the length
    of an upstream path and of a cache identity."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _PBF, "application/x-protobuf")

    response = admin_client.get(f"{_base(project)}/glyphs/{path}")

    assert response.status_code == 422
    assert fetch.urls == []


def test_a_style_whose_assets_sit_above_it_is_served_whole(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The layout that actually ships. OpenFreeMap serves an extensionless
    style at /styles/liberty whose fonts, sprites and TileJSON are SIBLINGS
    above it. A proxy pinned to the style's own directory drops all three and
    answers with a valid style naming nothing, which renders as a blank map and
    reports no error at all -- so this is the case that has to pass, not the
    tidy one where everything sits beside the style."""

    _allow_host(db_session, project, _HOST)
    monkeypatch.setitem(settings.basemap_style_urls, _SUFFIX, f"https://{_HOST}/styles/liberty")
    _reset_caches()
    source = basemap_module._source_token(f"https://{_HOST}/styles/liberty")
    document = json.dumps(
        {
            "version": 8,
            "glyphs": f"https://{_HOST}/fonts/{{fontstack}}/{{range}}.pbf",
            "sprite": f"https://{_HOST}/sprites/ofm_f384/ofm",
            "sources": {"openmaptiles": {"type": "vector", "url": f"https://{_HOST}/planet"}},
            "layers": [{"id": "building", "source": "openmaptiles", "type": "fill-extrusion"}],
        }
    ).encode()
    _upstream(monkeypatch, document, "application/json")

    base = _base(project, source)
    response = admin_client.get(f"{base}/style/styles/liberty")

    assert response.status_code == 200
    body = response.json()
    assert body["glyphs"] == f"{base}/glyphs/fonts/{{fontstack}}/{{range}}.pbf"
    assert body["sprite"] == f"{base}/sprite/sprites/ofm_f384/ofm"
    assert body["sources"]["openmaptiles"]["url"] == f"{base}/tilejson/planet"
    # Every layer survives: nothing was dropped, so the map draws.
    assert [layer["id"] for layer in body["layers"]] == ["building"]
    assert _HOST not in response.text


def test_a_missing_asset_is_remembered_rather_than_refetched(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, _HOST)
    fetch = _RefusingUpstream(404)
    monkeypatch.setattr(basemap_module, "fetch_public_url", fetch)

    first = admin_client.get(f"{_base(project)}/glyphs/styles/bright/fonts/Missing/0-255.pbf")
    second = admin_client.get(f"{_base(project)}/glyphs/styles/bright/fonts/Missing/0-255.pbf")

    assert first.status_code == 404
    assert second.status_code == 404
    assert len(fetch.urls) == 1


# ---------------------------------------------------------------------------
# Authorisation and configuration state
# ---------------------------------------------------------------------------


def test_configured_style_is_served_without_project_allowlist(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_host(db_session, project, "tiles.somewhere-else.example")
    fetch = _upstream(monkeypatch, _style_document(), "application/json")

    response = admin_client.get(f"{_base(project)}/style/styles/bright/style.json")

    assert response.status_code == 200
    assert fetch.urls == [_STYLE_URL]


def test_an_unauthenticated_caller_is_refused(
    client: TestClient, db_session: Session, project: Project, storage: _FakeStorage
) -> None:
    """Every one of these routes proves the caller's project role per request,
    cache hit or not: a role can be revoked mid-session."""

    _allow_host(db_session, project, _HOST)

    for path in (
        "style/style.json",
        "tilejson/data.json",
        "tiles/data/1/1/1.pbf",
        "glyphs/fonts/A/0-255.pbf",
        "sprite/styles/bright/sprite.json",
    ):
        response = client.get(f"{_base(project)}/{path}")
        assert response.status_code in (401, 403), path


def test_a_stale_source_token_is_gone_rather_than_served(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pane open across a configuration change reloads instead of quietly
    mixing two generations of one style."""

    _allow_host(db_session, project, _HOST)
    fetch = _upstream(monkeypatch, _style_document(), "application/json")

    response = admin_client.get(f"{_base(project, 'f' * 16)}/style/styles/bright/style.json")

    assert response.status_code == 410
    assert fetch.urls == []


def test_an_unconfigured_style_answers_409_on_the_serving_routes(
    admin_client: TestClient, db_session: Session, project: Project, storage: _FakeStorage
) -> None:
    """A deployment with no style document is the DEFAULT, not a broken one."""

    _allow_host(db_session, project, _HOST)

    response = admin_client.get(
        f"/api/network/basemap/{project.id}/nowhere/{_source()}/style/styles/bright/style.json"
    )

    assert response.status_code == 409
    assert "LODGE_BASEMAP_STYLE_URL_NOWHERE" in response.json()["detail"]


def test_a_malformed_source_token_is_rejected_before_the_project_lookup(
    admin_client: TestClient, db_session: Session, project: Project, storage: _FakeStorage
) -> None:
    _allow_host(db_session, project, _HOST)

    response = admin_client.get(f"{_base(project, 'not-hex')}/style/styles/bright/style.json")

    assert response.status_code == 422
