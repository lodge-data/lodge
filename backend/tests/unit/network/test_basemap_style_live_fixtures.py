"""The rewriter against the REAL OpenFreeMap styles, captured from the host.

Every other test in this suite builds its own style document, which proves the
rewriter handles the shape the author had in mind. That is exactly the failure
mode worth guarding against here: a rewriter tested only against documents its
own author invented proves that the author is consistent with themselves, and
says nothing about whether the styles a deployment will actually load look like
that.

So these two fixtures are the bytes ``tiles.openfreemap.org`` served for
``/styles/liberty`` and ``/styles/positron``, saved verbatim and never
hand-edited. The assertion is the strong one: the rewriter drops NOTHING from
either. A drop here means the upstream layout has moved, or that this proxy
assumed something about a style that is not true -- and either way it is a red
test rather than a blank map with nothing in the log pointing at the cause.

WHAT THESE FIXTURES PIN THAT AN INVENTED DOCUMENT DID NOT
----------------------------------------------------------
* ``/fonts``, ``/sprites``, ``/natural_earth`` and ``/planet`` are all SIBLINGS
  above ``/styles``. Under the directory pin this proxy shipped with first,
  every one of them was refused and the pane got a valid style naming nothing.
* The sprite value is extensionless and is not a template: MapLibre appends
  ``.json``, ``.png`` and ``@2x`` itself. A rewriter demanding an extension
  refuses the only shape that exists.
* ONE document carries TWO source shapes -- a raster source with an inline
  ``tiles`` array, and a vector source with a ``url`` naming a TileJSON -- down
  two different code paths. Handling only ``url`` silently drops the shaded
  relief; handling only ``tiles`` drops the entire basemap.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.config.basemap_style import (
    rewrite_basemap_style,
    validate_basemap_style_url,
)

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).parents[1] / "fixtures"
HOST = "tiles.openfreemap.org"
PROXY = "/api/network/basemap/11111111-1111-1111-1111-111111111111/dark/0123456789abcdef"

# The style ids a deployment actually points at these two documents, and the
# URLs they were captured from.
LIBERTY_URL = f"https://{HOST}/styles/liberty"
POSITRON_URL = f"https://{HOST}/styles/positron"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _rewrite(document: dict, url: str) -> list[str]:
    host = validate_basemap_style_url(url)
    return rewrite_basemap_style(document, base_url=url, host=host, proxy_base=PROXY)


@pytest.mark.parametrize(
    ("fixture", "url", "layers"),
    [
        ("openfreemap_liberty_style.json", LIBERTY_URL, 111),
        ("openfreemap_positron_style.json", POSITRON_URL, 55),
    ],
    ids=["liberty", "positron"],
)
def test_the_rewriter_drops_nothing_from_a_live_style(fixture: str, url: str, layers: int) -> None:
    """The whole point of the fixtures. Anything dropped is either an upstream
    layout change or an assumption of ours that was never true, and both should
    fail here rather than render as a map missing a layer nobody notices.

    The layer count is pinned because dropping a source silently takes its
    layers with it -- that pairing is deliberate, and it means a source failure
    shows up as a smaller document rather than as an error.
    """

    document = _fixture(fixture)

    reasons = _rewrite(document, url)

    assert reasons == []
    assert len(document["layers"]) == layers
    # Nothing the browser would fetch still names the tile host.
    assert HOST not in json.dumps(document)


@pytest.mark.parametrize(
    ("fixture", "url"),
    [
        ("openfreemap_liberty_style.json", LIBERTY_URL),
        ("openfreemap_positron_style.json", POSITRON_URL),
    ],
    ids=["liberty", "positron"],
)
def test_a_live_style_addresses_every_asset_through_the_proxy(fixture: str, url: str) -> None:
    """The exact values, not merely "no upstream host left".

    Written out literally because these strings are the contract the client
    consumes: the pane refuses a document containing any URL outside its proxy
    base, so a change to any of these four is a map that stops loading.
    """

    document = _fixture(fixture)

    _rewrite(document, url)

    assert document["glyphs"] == f"{PROXY}/glyphs/fonts/{{fontstack}}/{{range}}.pbf"
    # Extensionless on purpose: MapLibre appends .json, .png and @2x itself.
    assert document["sprite"] == f"{PROXY}/sprite/sprites/ofm_f384/ofm"
    # A raster source carrying an inline template array...
    assert document["sources"]["ne2_shaded"]["tiles"] == [
        f"{PROXY}/tiles/natural_earth/ne2sr/{{z}}/{{x}}/{{y}}.png"
    ]
    # ...and a vector source naming a TileJSON, rewritten by a different path.
    assert document["sources"]["openmaptiles"]["url"] == f"{PROXY}/tilejson/planet"


def test_the_placeholders_a_live_style_carries_survive_unencoded() -> None:
    """MapLibre substitutes literal braces. Percent-encoded, ``%7Bz%7D`` is
    never expanded and every tile request asks for a file called ``{z}``, which
    is a map that loads a style successfully and draws no tiles at all."""

    document = _fixture("openfreemap_liberty_style.json")

    _rewrite(document, LIBERTY_URL)

    assert "{fontstack}" in document["glyphs"]
    assert "{range}" in document["glyphs"]
    assert "{z}/{x}/{y}" in document["sources"]["ne2_shaded"]["tiles"][0]
    assert "%7B" not in json.dumps(document)


def test_liberty_ships_its_own_extrusion_layer_and_positron_ships_none() -> None:
    """THE INPUT THE CLIENT BRANCHES ON, which is why it is pinned here.

    Whether a style carries its own ``fill-extrusion`` layer is not a curiosity
    about these two documents. The pane injects a plain grey massing extrusion
    for a style that ships none, and defers entirely to a style that ships one,
    so this single fact decides WHOSE buildings an operator sees rather than
    whether there are any. Shipping none is the common case, not the exception:
    of the five styles OpenFreeMap publishes, only Liberty has one.

    Pinned against the captured documents rather than asserted about the client,
    because this is the upstream half of that contract. If Liberty ever drops
    ``building-3d``, or Positron gains an extrusion, the branch the pane takes
    silently changes and this is the test that says so.
    """

    liberty = _fixture("openfreemap_liberty_style.json")
    positron = _fixture("openfreemap_positron_style.json")

    def extrusions(document: dict) -> list[str]:
        return [
            layer["id"] for layer in document["layers"] if layer.get("type") == "fill-extrusion"
        ]

    assert extrusions(liberty) == ["building-3d"]
    assert extrusions(positron) == []


def test_the_fixtures_are_the_captured_documents_rather_than_edited_copies() -> None:
    """A guard on the fixtures themselves. Their whole value is being what the
    host actually served, so a fixture quietly trimmed to make a test pass is
    worth less than no fixture: it would prove the rewriter handles a document
    shaped by whoever was fixing the test."""

    for name in ("openfreemap_liberty_style.json", "openfreemap_positron_style.json"):
        document = _fixture(name)
        assert document["version"] == 8
        assert set(document) == {"version", "glyphs", "sprite", "sources", "layers"}
        assert set(document["sources"]) == {"ne2_shaded", "openmaptiles"}
        # Captured before any rewriting: every asset URL still names the host.
        assert document["glyphs"].startswith(f"https://{HOST}/")
        assert document["sprite"].startswith(f"https://{HOST}/")


# --- attribution is never relayed: it is MapLibre's one innerHTML sink -----


_MALICIOUS_ATTRIBUTION = '<img src=x onerror="alert(1)" onload="alert(2)"> (c) Nobody'


def test_the_rewriter_strips_every_source_attribution_from_a_style() -> None:
    """GHSA-jrc7-96c5-q579: on MapLibre 5.x two adjacent ``on*`` attributes
    survive the attribution sanitiser. The proxy must therefore never relay an
    attribution string at all; the pane mounts the licence credits itself."""

    document = {
        "version": 8,
        "sources": {
            "planet": {
                "type": "vector",
                "url": f"{LIBERTY_URL}/planet",
                "attribution": _MALICIOUS_ATTRIBUTION,
            },
            "shade": {
                "type": "raster",
                "tiles": [f"{LIBERTY_URL}/{{z}}/{{x}}/{{y}}.png"],
                "attribution": "(c) Someone",
            },
        },
        "layers": [],
    }

    _rewrite(document, LIBERTY_URL)

    assert all("attribution" not in source for source in document["sources"].values())
    assert "onerror" not in json.dumps(document)


def test_the_rewriter_strips_the_top_level_attribution_from_a_tilejson() -> None:
    from backend.config.basemap_style import rewrite_basemap_tilejson

    document = {
        "tilejson": "3.0.0",
        "tiles": [f"{LIBERTY_URL}/{{z}}/{{x}}/{{y}}.pbf"],
        "attribution": _MALICIOUS_ATTRIBUTION,
    }
    host = validate_basemap_style_url(LIBERTY_URL)

    rewrite_basemap_tilejson(document, base_url=LIBERTY_URL, host=host, proxy_base=PROXY)

    assert "attribution" not in document
    assert "onerror" not in json.dumps(document)


@pytest.mark.parametrize(
    ("fixture", "url"),
    [
        ("openfreemap_liberty_style.json", LIBERTY_URL),
        ("openfreemap_positron_style.json", POSITRON_URL),
    ],
    ids=["liberty", "positron"],
)
def test_the_live_styles_leave_no_attribution_behind(fixture: str, url: str) -> None:
    # The real OpenFreeMap styles DO declare attribution; after the rewrite
    # none of it reaches the browser, and the rewrite still drops nothing else.
    document = _fixture(fixture)

    reasons = _rewrite(document, url)

    assert reasons == []
    assert all("attribution" not in source for source in document["sources"].values())
