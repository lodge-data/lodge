"""Style-document validation and rewriting, as pure functions.

The route tests prove the guards are wired up. These prove the guards
themselves, which is where the escapes actually live: a URL that leaves the
host, a placeholder that must survive rewriting and one that must not, and the
pairing that keeps a dropped source from taking the whole map down with it.

Two shapes are exercised deliberately. The first is a tidy style whose assets
sit beside it. The second is the layout every real hosted style actually has --
OpenFreeMap's, with the style at ``/styles/liberty`` and its fonts, sprites and
tiles in SIBLING directories above it, all extensionless. The proxy pins to the
host rather than to a directory precisely because of the second, and a test
suite that only had the first would go green on a proxy that serves a blank
map.
"""

from __future__ import annotations

import pytest

from backend.config.basemap_style import (
    BasemapStyleConfigError,
    BasemapStyleUriError,
    basemap_style_relative_path,
    basemap_style_upstream_url,
    basemap_style_urls_from_environ,
    resolve_basemap_style_child,
    rewrite_basemap_style,
    rewrite_basemap_tilejson,
    validate_basemap_style_url,
)

pytestmark = pytest.mark.unit

STYLE_URL = "https://tiles.example.com/styles/bright/style.json"
HOST = "tiles.example.com"
PROXY = "/api/network/basemap/p/maplibre/abcdef0123456789"

# The OpenFreeMap layout, which is the one that matters: an extensionless style
# document whose assets live above its own directory.
OFM_URL = "https://tiles.openfreemap.org/styles/liberty"
OFM_HOST = "tiles.openfreemap.org"


def _style(**overrides: object) -> dict:
    document: dict = {
        "version": 8,
        "glyphs": "https://tiles.example.com/styles/bright/fonts/{fontstack}/{range}.pbf",
        "sprite": "https://tiles.example.com/styles/bright/sprite",
        "sources": {
            "osm": {
                "type": "vector",
                "tiles": ["https://tiles.example.com/styles/bright/data/{z}/{x}/{y}.pbf"],
            }
        },
        "layers": [{"id": "buildings", "source": "osm", "type": "fill-extrusion"}],
    }
    document.update(overrides)
    return document


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_environ_reads_only_suffixed_variables() -> None:
    """The bare prefix is not a style. Unlike the tile template there is no
    catch-all, because a style that answers for every name serves one style's
    map under another style's token."""

    values = basemap_style_urls_from_environ(
        {
            "LODGE_BASEMAP_STYLE_URL_MAPLIBRE": STYLE_URL,
            "LODGE_BASEMAP_STYLE_URL": STYLE_URL,
            "LODGE_BASEMAP_STYLE_URLX": STYLE_URL,
        }
    )

    assert values == {"MAPLIBRE": STYLE_URL}


def test_a_style_url_names_its_host() -> None:
    assert validate_basemap_style_url(STYLE_URL) == HOST
    assert basemap_style_relative_path(STYLE_URL) == "styles/bright/style.json"


def test_an_extensionless_style_url_is_accepted() -> None:
    """OpenFreeMap serves its style at ``/styles/liberty``. Requiring ``.json``
    refuses the style at config load, which is a deployment that cannot draw a
    map and an operator with no way to fix it."""

    assert validate_basemap_style_url(OFM_URL) == OFM_HOST
    assert basemap_style_relative_path(OFM_URL) == "styles/liberty"


@pytest.mark.parametrize(
    "url",
    [
        "http://tiles.example.com/styles/bright/style.json",
        "https://tiles.example.com/styles/{style}/style.json",
        "https://tiles.example.com/styles/bright/style.json?key=secret",
        "https://tiles.example.com/styles/bright/",
        "https://tiles.example.com/styles/bright/tiles.pbf",
    ],
    ids=["not-https", "placeholder", "query", "directory", "not-a-document"],
)
def test_a_style_url_that_could_never_be_served_is_refused(url: str) -> None:
    """Every one of these is refused at CONFIG LOAD, so the operator learns it
    from a failed boot rather than from an analyst reporting a blank pane. A
    placeholder is refused because a host that is not knowable at configuration
    time cannot be put in a project's egress allowlist."""

    with pytest.raises(BasemapStyleConfigError):
        validate_basemap_style_url(url)


# ---------------------------------------------------------------------------
# Child resolution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("data/{z}/{x}/{y}.pbf", "styles/bright/data/{z}/{x}/{y}.pbf"),
        ("./sprite", "styles/bright/sprite"),
        ("https://tiles.example.com/styles/bright/deeper/a.png", "styles/bright/deeper/a.png"),
        ("/fonts/{fontstack}/{range}.pbf", "fonts/{fontstack}/{range}.pbf"),
        # Above the style's own directory, which is where every real host keeps
        # its fonts and tiles. Under a directory pin this was refused and the
        # map drew nothing.
        ("../../planet", "planet"),
    ],
    ids=["relative-template", "dot-relative", "absolute", "root-relative", "above-the-style"],
)
def test_a_child_url_resolves_to_its_remainder(uri: str, expected: str) -> None:
    """Placeholders survive resolution. The client expands them into a path
    segment that comes back to this proxy and is re-checked there, so carrying
    them is not a hole; encoding them is a map that requests a file called
    ``{z}``."""

    assert resolve_basemap_style_child(base_url=STYLE_URL, uri=uri, host=HOST) == expected


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/x.pbf",
        "//evil.example/x.pbf",
        "http://tiles.example.com/styles/bright/x.pbf",
        "data/{z}/{x}/{y}.pbf?key=secret",
        "https://{host}.example.com/styles/bright/x.pbf",
        "",
    ],
    ids=["other-host", "scheme-relative", "not-https", "query", "placeholder-host", "empty"],
)
def test_a_child_url_that_leaves_the_host_is_refused(uri: str) -> None:
    with pytest.raises(BasemapStyleUriError):
        resolve_basemap_style_child(base_url=STYLE_URL, uri=uri, host=HOST)


def test_a_traversal_stays_on_the_host_rather_than_escaping_to_another() -> None:
    """The pin is the host, so there is nothing above to traverse INTO: a
    ``..`` chain collapses to a path on the same host, and the host is the thing
    the project's egress allowlist authorised. What must never happen is a
    remainder that rebuilds into a different authority."""

    assert (
        resolve_basemap_style_child(
            base_url=STYLE_URL, uri="deeper/../../../../../etc/x.pbf", host=HOST
        )
        == "etc/x.pbf"
    )
    with pytest.raises(BasemapStyleUriError):
        basemap_style_upstream_url(host=HOST, port=None, remainder="/evil.example/x.pbf")


def test_an_upstream_url_is_rebuilt_and_re_checked() -> None:
    """The remainder arrives from the CLIENT, which expanded a placeholder to
    produce it, so it is normalised again rather than trusted because this
    proxy emitted the template it came from."""

    assert (
        basemap_style_upstream_url(host=HOST, port=None, remainder="data/1/2/3.pbf")
        == "https://tiles.example.com/data/1/2/3.pbf"
    )
    # Load-bearing encoding: a sprite is asked for as ``sprite@2x.png`` and a
    # font stack carries commas and spaces.
    assert basemap_style_upstream_url(
        host=HOST, port=None, remainder="fonts/Noto Sans,Arial/0-255.pbf"
    ) == ("https://tiles.example.com/fonts/Noto%20Sans,Arial/0-255.pbf")


# ---------------------------------------------------------------------------
# Style rewriting
# ---------------------------------------------------------------------------


def test_every_url_a_style_names_is_rewritten_onto_the_proxy() -> None:
    document = _style()

    reasons = rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert reasons == []
    assert document["glyphs"] == f"{PROXY}/glyphs/styles/bright/fonts/{{fontstack}}/{{range}}.pbf"
    assert document["sprite"] == f"{PROXY}/sprite/styles/bright/sprite"
    assert document["sources"]["osm"]["tiles"] == [
        f"{PROXY}/tiles/styles/bright/data/{{z}}/{{x}}/{{y}}.pbf"
    ]
    # The invariant, stated over the whole document: nothing the browser would
    # fetch names a tile host.
    assert HOST not in str(document)


def test_the_openfreemap_layout_survives_rewriting() -> None:
    """The shape that actually ships: an extensionless style whose TileJSON,
    fonts and sprites are siblings ABOVE it. Under a directory pin every one of
    these was dropped and the pane got a style naming nothing -- a blank map
    that reports no error."""

    document = {
        "version": 8,
        "glyphs": f"https://{OFM_HOST}/fonts/{{fontstack}}/{{range}}.pbf",
        "sprite": f"https://{OFM_HOST}/sprites/ofm_f384/ofm",
        "sources": {"openmaptiles": {"type": "vector", "url": f"https://{OFM_HOST}/planet"}},
        "layers": [{"id": "building", "source": "openmaptiles", "type": "fill-extrusion"}],
    }

    reasons = rewrite_basemap_style(document, base_url=OFM_URL, host=OFM_HOST, proxy_base=PROXY)

    assert reasons == []
    assert document["glyphs"] == f"{PROXY}/glyphs/fonts/{{fontstack}}/{{range}}.pbf"
    assert document["sprite"] == f"{PROXY}/sprite/sprites/ofm_f384/ofm"
    # Extensionless TileJSON, which a suffix rule would have refused.
    assert document["sources"]["openmaptiles"]["url"] == f"{PROXY}/tilejson/planet"
    assert document["layers"] == [
        {"id": "building", "source": "openmaptiles", "type": "fill-extrusion"}
    ]
    assert OFM_HOST not in str(document)


def test_a_tilejson_source_is_sent_to_the_tilejson_route() -> None:
    """Never to the tile route. A TileJSON reached as opaque bytes would be
    parsed in the browser and every template inside it resolved against the
    tile host, which is the second-level escape that makes a one-level rewrite
    worthless."""

    document = _style(
        sources={"osm": {"type": "vector", "url": f"https://{HOST}/styles/bright/data.json"}}
    )

    rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert document["sources"]["osm"]["url"] == f"{PROXY}/tilejson/styles/bright/data.json"


def test_a_source_url_naming_an_asset_is_refused_by_the_document_route() -> None:
    """The document routes PARSE what they fetch, so an asset addressed through
    one would be read as JSON and rewritten. The shape test is what keeps a
    ``.png`` out of a route that parses."""

    document = _style(
        sources={"osm": {"type": "vector", "url": f"https://{HOST}/styles/bright/tile.png"}},
        layers=[{"id": "l", "source": "osm", "type": "raster"}],
    )

    rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert document["sources"] == {}
    assert document["layers"] == []


def test_a_source_on_another_host_is_dropped_with_the_layers_that_used_it() -> None:
    """Dropping the source alone would be worse than useless: MapLibre treats a
    layer naming an absent source as a style validation error and renders
    nothing at all, so one refused URL would blank the pane."""

    document = _style(
        sources={
            "osm": {
                "type": "vector",
                "tiles": [f"https://{HOST}/styles/bright/data/{{z}}/{{x}}/{{y}}.pbf"],
            },
            "elsewhere": {"type": "raster", "tiles": ["https://evil.example/{z}/{x}/{y}.png"]},
        },
        layers=[
            {"id": "buildings", "source": "osm", "type": "fill-extrusion"},
            {"id": "leak", "source": "elsewhere", "type": "raster"},
        ],
        terrain={"source": "elsewhere", "exaggeration": 1},
    )

    reasons = rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert "elsewhere" not in document["sources"]
    assert [layer["id"] for layer in document["layers"]] == ["buildings"]
    # Terrain names its source by id at the top level and fails the same way.
    assert "terrain" not in document
    assert "evil.example" not in str(document)
    assert reasons


def test_a_source_type_the_walk_does_not_know_is_dropped() -> None:
    """An unfamiliar type is an unfamiliar set of URL-bearing keys, and passing
    one through unexamined is how a value reaches the browser still naming a
    tile host."""

    document = _style(
        sources={"odd": {"type": "batched-model", "url": f"https://{HOST}/styles/bright/x.json"}},
        layers=[{"id": "odd-layer", "source": "odd", "type": "fill"}],
    )

    rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert document["sources"] == {}
    assert document["layers"] == []


def test_inline_geojson_survives_and_a_geojson_url_does_not() -> None:
    inline = _style(sources={"pins": {"type": "geojson", "data": {"type": "FeatureCollection"}}})
    remote = _style(
        sources={"pins": {"type": "geojson", "data": f"https://{HOST}/styles/bright/pins.json"}},
        layers=[{"id": "pins", "source": "pins", "type": "circle"}],
    )

    rewrite_basemap_style(inline, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)
    rewrite_basemap_style(remote, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    # Inline data travels inside the document this proxy already fetched, so
    # there is nothing left for the browser to request.
    assert inline["sources"]["pins"]["data"] == {"type": "FeatureCollection"}
    # There is no route that serves a GeoJSON URL, so the source goes rather
    # than being emitted as something that 404s.
    assert remote["sources"] == {}
    assert remote["layers"] == []


def test_glyphs_that_cannot_be_served_are_removed_not_forwarded() -> None:
    """A style with no glyphs draws its geometry without labels, which is a
    readable map. Left pointing upstream it is the browser fetching from a font
    host on the first label it draws."""

    document = _style(glyphs="https://fonts.example/{fontstack}/{range}.pbf")

    rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert "glyphs" not in document
    assert "fonts.example" not in str(document)


def test_the_multi_sprite_form_is_rewritten_entry_by_entry() -> None:
    """The ids are referenced by ``icon-image`` values elsewhere in the
    document, so handling only the first entry is a style whose icons silently
    come from a CDN."""

    document = _style(
        sprite=[
            {"id": "base", "url": f"https://{HOST}/styles/bright/sprite"},
            {"id": "extra", "url": "https://icons.example/sheet"},
        ]
    )

    rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert document["sprite"] == [{"id": "base", "url": f"{PROXY}/sprite/styles/bright/sprite"}]
    assert "icons.example" not in str(document)


def test_attribution_is_never_relayed() -> None:
    """Attribution is the one string MapLibre renders as HTML, and on the 5.x
    line the pane is pinned to, its sanitiser lets adjacent ``on*`` handlers
    through (GHSA-jrc7-96c5-q579). So the proxy relays none of it -- not even a
    benign link. The licence obligation is still honoured: the pane mounts the
    OpenStreetMap and OpenFreeMap credits from its own constants, written for
    exactly a style whose sources declare none."""

    document = _style()
    document["sources"]["osm"]["attribution"] = '<a href="https://www.openstreetmap.org/">OSM</a>'

    rewrite_basemap_style(document, base_url=STYLE_URL, host=HOST, proxy_base=PROXY)

    assert "attribution" not in document["sources"]["osm"]


def test_a_tilejson_has_its_templates_rewritten() -> None:
    document = {
        "tilejson": "2.2.0",
        "tiles": [
            f"https://{HOST}/data/{{z}}/{{x}}/{{y}}.pbf",
            "https://evil.example/{z}/{x}/{y}.pbf",
        ],
    }

    reasons = rewrite_basemap_tilejson(
        document,
        base_url=f"https://{HOST}/planet",
        host=HOST,
        proxy_base=PROXY,
    )

    assert document["tiles"] == [f"{PROXY}/tiles/data/{{z}}/{{x}}/{{y}}.pbf"]
    assert reasons
    assert "evil.example" not in str(document)
