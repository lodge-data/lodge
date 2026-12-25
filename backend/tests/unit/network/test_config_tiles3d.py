"""The 3D Tiles URL rules, which are the whole security model of the proxy.

Every case here is a refusal the route depends on being made in exactly one
place. The traversal and absolute-URL fixtures are the ones that matter most:
they are the two ways a document fetched from a third party turns a proxy into
an open one, and both look harmless as raw strings.
"""

from __future__ import annotations

import pytest

from backend.config.tiles3d import (
    Tiles3DConfigError,
    Tiles3DUriError,
    parse_tiles3d_entity_key,
    resolve_tiles3d_child,
    rewrite_tileset_uris,
    tiles3d_entity_keys_from_environ,
    tiles3d_root_relative_path,
    tiles3d_root_urls_from_environ,
    tiles3d_upstream_url,
    validate_tiles3d_root_url,
)

ROOT = "https://tiles.example.com/city/blocks/tileset.json"
HOST = "tiles.example.com"
PREFIX = "/city/blocks/"
PROXY = "/api/network/tiles3d/p1/city/0123456789abcdef"


# ---------------------------------------------------------------------------
# Environment and root URL
# ---------------------------------------------------------------------------


def test_root_urls_are_keyed_by_variable_suffix() -> None:
    environ = {
        "LODGE_TILES3D_ROOT_URL_CITY": ROOT,
        "LODGE_TILES3D_ROOT_URL_PLANT": "  https://a.example/x/tileset.json  ",
        # No suffix is not a set: unlike the basemap there is no default one.
        "LODGE_TILES3D_ROOT_URL": ROOT,
        "LODGE_TILES3D_ROOT_URL_EMPTY": "   ",
        "UNRELATED": "x",
    }
    assert tiles3d_root_urls_from_environ(environ) == {
        "CITY": ROOT,
        "PLANT": "https://a.example/x/tileset.json",
    }


def test_entity_keys_are_read_from_their_own_prefix() -> None:
    environ = {
        "LODGE_TILES3D_ENTITY_KEY_CITY": "entity_id:lodge_entity_id",
        "LODGE_TILES3D_ROOT_URL_CITY": ROOT,
    }
    assert tiles3d_entity_keys_from_environ(environ) == {"CITY": "entity_id:lodge_entity_id"}


def test_root_url_yields_host_and_directory_prefix() -> None:
    assert validate_tiles3d_root_url(ROOT) == (HOST, PREFIX)


def test_root_relative_path_is_the_remainder_under_the_prefix() -> None:
    assert tiles3d_root_relative_path(ROOT) == "tileset.json"


@pytest.mark.parametrize(
    "url",
    [
        "http://tiles.example.com/city/tileset.json",
        "https://tiles.example.com/city/{z}/tileset.json",
        "https://tiles.example.com/city/tileset.json?token=abc",
        "https://tiles.example.com/city/tileset.json#frag",
        "https:///city/tileset.json",
        "https://tiles.example.com/city/model.b3dm",
    ],
    ids=["not-https", "placeholder", "query", "fragment", "no-host", "not-a-tileset"],
)
def test_unusable_root_urls_are_refused(url: str) -> None:
    with pytest.raises(Tiles3DConfigError):
        validate_tiles3d_root_url(url)


# ---------------------------------------------------------------------------
# Child URI resolution: the traversal and open-proxy guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("model.b3dm", "model.b3dm"),
        ("./deeper/model.b3dm", "deeper/model.b3dm"),
        ("deeper/../model.b3dm", "model.b3dm"),
        ("/city/blocks/deeper/model.b3dm", "deeper/model.b3dm"),
        (ROOT.replace("tileset.json", "sub/tileset.json"), "sub/tileset.json"),
        ("  model.b3dm  ", "model.b3dm"),
    ],
    ids=["relative", "dot-relative", "inner-traversal", "absolute-path", "absolute-url", "spaces"],
)
def test_child_uris_inside_the_prefix_resolve_to_their_remainder(uri: str, expected: str) -> None:
    assert resolve_tiles3d_child(base_url=ROOT, uri=uri, host=HOST, prefix=PREFIX) == expected


@pytest.mark.parametrize(
    "uri",
    [
        "../../../etc/passwd.b3dm",
        "deeper/../../../secrets.b3dm",
        "/etc/passwd.b3dm",
        "https://other.example.com/city/blocks/model.b3dm",
        "//other.example.com/city/blocks/model.b3dm",
        "http://tiles.example.com/city/blocks/model.b3dm",
        "https://tiles.example.com/city/blocks/model.b3dm?sig=abc",
        "https://tiles.example.com/city/blocks/model.b3dm#f",
        "https://tiles.example.com:8443/city/blocks/model.b3dm",
        "",
        "   ",
        ".",
    ],
    ids=[
        "traversal-above-root",
        "traversal-through-child",
        "absolute-path-outside",
        "other-host-absolute",
        "scheme-relative-other-host",
        "downgraded-scheme",
        "signed-query",
        "fragment",
        "other-port",
        "empty",
        "blank",
        "directory-itself",
    ],
)
def test_child_uris_that_escape_are_refused(uri: str) -> None:
    with pytest.raises(Tiles3DUriError):
        resolve_tiles3d_child(base_url=ROOT, uri=uri, host=HOST, prefix=PREFIX)


def test_a_nested_tileset_resolves_its_children_against_itself() -> None:
    """A child of a nested tileset is relative to THAT document, not the root.

    Resolving against the root instead would silently address the wrong file
    for every set whose converter emits per-directory tilesets, which is most
    of them.
    """

    nested = "https://tiles.example.com/city/blocks/north/tileset.json"
    assert (
        resolve_tiles3d_child(base_url=nested, uri="model.b3dm", host=HOST, prefix=PREFIX)
        == "north/model.b3dm"
    )


# ---------------------------------------------------------------------------
# Re-deriving the upstream URL from a client-supplied remainder
# ---------------------------------------------------------------------------


def test_upstream_url_is_rebuilt_under_the_prefix() -> None:
    assert (
        tiles3d_upstream_url(host=HOST, prefix=PREFIX, port=None, remainder="north/model.b3dm")
        == "https://tiles.example.com/city/blocks/north/model.b3dm"
    )


def test_upstream_url_keeps_a_non_default_port() -> None:
    assert (
        tiles3d_upstream_url(host=HOST, prefix=PREFIX, port=8443, remainder="model.b3dm")
        == "https://tiles.example.com:8443/city/blocks/model.b3dm"
    )


@pytest.mark.parametrize(
    "remainder",
    ["../secrets.b3dm", "north/../../secrets.b3dm", "/etc/passwd", "", "."],
    ids=["up-one", "up-two", "absolute", "empty", "prefix-itself"],
)
def test_upstream_url_refuses_a_remainder_that_escapes(remainder: str) -> None:
    """The remainder arrives from the CLIENT on the content route, so it is
    re-checked rather than trusted because the server emitted one like it."""

    with pytest.raises(Tiles3DUriError):
        tiles3d_upstream_url(host=HOST, prefix=PREFIX, port=None, remainder=remainder)


# ---------------------------------------------------------------------------
# The rewrite walk
# ---------------------------------------------------------------------------


def _rewrite(document: dict, **overrides: object) -> list[str]:
    kwargs: dict = {
        "base_url": ROOT,
        "host": HOST,
        "prefix": PREFIX,
        "proxy_base": PROXY,
        "max_nodes": 20_000,
        "max_depth": 12,
    }
    kwargs.update(overrides)
    return rewrite_tileset_uris(document, **kwargs)  # type: ignore[arg-type]


def test_content_uris_are_rewritten_onto_the_proxy() -> None:
    document = {
        "root": {
            "content": {"uri": "a.b3dm"},
            "children": [
                {"content": {"uri": "deeper/b.pnts"}},
                {"content": {"url": "legacy.cmpt"}},
            ],
        }
    }
    assert _rewrite(document) == []
    root = document["root"]
    assert root["content"]["uri"] == f"{PROXY}/content/a.b3dm"
    assert root["children"][0]["content"]["uri"] == f"{PROXY}/content/deeper/b.pnts"
    legacy = root["children"][1]["content"]
    assert legacy["uri"] == f"{PROXY}/content/legacy.cmpt"
    # The legacy key is not left beside the rewritten one: a client that
    # prefers ``url`` would follow it straight to the tile host.
    assert "url" not in legacy


def test_a_nested_tileset_is_routed_back_through_the_tileset_route() -> None:
    """The second level has to recurse through the proxy.

    Sent to ``/content/`` a nested tileset would reach the browser as opaque
    bytes, be parsed there, and have every uri inside it resolved against the
    tile host -- which makes a one-level rewrite worth nothing.
    """

    document = {"root": {"content": {"uri": "north/tileset.json"}}}
    assert _rewrite(document) == []
    assert document["root"]["content"]["uri"] == f"{PROXY}/tileset/north/tileset.json"


def test_1_1_multiple_contents_are_rewritten_too() -> None:
    document = {
        "root": {"contents": [{"uri": "a.b3dm"}, {"uri": "b.glb"}, {"uri": "../away.b3dm"}]}
    }
    reasons = _rewrite(document)
    assert len(reasons) == 1
    assert [entry["uri"] for entry in document["root"]["contents"]] == [
        f"{PROXY}/content/a.b3dm",
        f"{PROXY}/content/b.glb",
    ]


def test_a_refused_uri_is_removed_rather_than_left_pointing_upstream() -> None:
    document = {
        "root": {
            "content": {"uri": "https://evil.example/x.b3dm"},
            "children": [{"content": {"uri": "ok.b3dm"}}],
        }
    }
    reasons = _rewrite(document)
    assert reasons and "leaves the configured host" in reasons[0]
    assert "content" not in document["root"]
    assert document["root"]["children"][0]["content"]["uri"] == f"{PROXY}/content/ok.b3dm"


def test_an_unsupported_suffix_is_removed() -> None:
    document = {"root": {"content": {"uri": "manifest.yaml"}}}
    reasons = _rewrite(document)
    assert reasons and "unsupported content suffix" in reasons[0]
    assert "content" not in document["root"]


def test_content_below_the_depth_cap_is_stripped_but_still_visited() -> None:
    """Descending past the cap is the point.

    Stopping the walk at the cap would leave every node below it holding its
    original upstream uri, which is the disclosure the module exists to
    prevent hidden behind a limit that reads like a performance guard.
    """

    deep: dict = {"content": {"uri": "deep.b3dm"}}
    node = deep
    for _ in range(4):
        node = {"content": {"uri": "mid.b3dm"}, "children": [node]}
    document = {"root": node}

    reasons = _rewrite(document, max_depth=1)
    assert any("below the depth cap" in reason for reason in reasons)

    def assert_no_upstream(current: dict) -> None:
        content = current.get("content")
        if isinstance(content, dict):
            assert content["uri"].startswith(PROXY)
        for child in current.get("children", []):
            assert_no_upstream(child)

    assert_no_upstream(document["root"])


def test_the_node_cap_fails_closed() -> None:
    """A half-rewritten document is worse than none: the half that is not
    rewritten names a tile host, and the caller cannot tell which half."""

    node: dict = {"content": {"uri": "leaf.b3dm"}}
    for _ in range(10):
        node = {"content": {"uri": "mid.b3dm"}, "children": [node]}
    with pytest.raises(Tiles3DUriError):
        _rewrite({"root": node}, max_nodes=3)


def test_implicit_tiling_is_refused_outright() -> None:
    """Implicit tiling addresses subtrees through a {level}/{x}/{y} template
    the client expands itself, so there is no finite set of URIs to rewrite."""

    document = {"root": {"implicitTiling": {"subdivisionScheme": "QUADTREE"}}}
    with pytest.raises(Tiles3DUriError):
        _rewrite(document)


def test_a_document_with_no_root_is_left_alone() -> None:
    assert _rewrite({"asset": {"version": "1.0"}}) == []


def test_a_content_that_is_not_an_object_is_dropped() -> None:
    document = {"root": {"content": "a.b3dm"}}
    reasons = _rewrite(document)
    assert reasons == ["content was not an object"]
    assert "content" not in document["root"]


# ---------------------------------------------------------------------------
# Entity key declarations
# ---------------------------------------------------------------------------


def test_entity_id_declaration() -> None:
    assert parse_tiles3d_entity_key("entity_id:lodge_entity_id") == {
        "kind": "entity_id",
        "batch_property": "lodge_entity_id",
    }


def test_property_declaration() -> None:
    assert parse_tiles3d_entity_key("property:Facility:site_code:lodge_site") == {
        "kind": "property",
        "entity_type": "Facility",
        "property_name": "site_code",
        "batch_property": "lodge_site",
    }


@pytest.mark.parametrize(
    "declaration",
    [
        "",
        "   ",
        "entity_id",
        "entity_id:",
        "entity_id:a:b",
        "property:Facility:site_code",
        "property:Facility::lodge_site",
        "property:Facility:site_code:lodge_site:extra",
        "lookup:Facility:site_code:lodge_site",
    ],
)
def test_malformed_declarations_are_refused_at_config_load(declaration: str) -> None:
    """A malformed declaration is the failure with no symptom: the buildings
    draw, the clicks land, and nothing is ever selected."""

    with pytest.raises(Tiles3DConfigError):
        parse_tiles3d_entity_key(declaration)
