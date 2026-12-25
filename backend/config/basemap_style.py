"""MapLibre style-document configuration, URL validation and rewriting.

A MapLibre style is not a tile source. It is a DOCUMENT that names every other
thing the map will fetch: the tile pyramids under ``sources``, the font ranges
under ``glyphs``, the icon sheet under ``sprite``. Handed to a browser
unchanged, it turns one proxied request into a dozen direct ones to a tile
host, which is exactly the disclosure ``basemap.py`` exists to prevent. So the
document is rewritten server side, and this module owns the string handling for
that: reading the configured style URLs out of the environment, deciding
whether a configured style URL can be allowlisted at all, and deciding whether
a URL found INSIDE the document may be re-emitted through the proxy.

The discipline is the one ``config_tiles3d`` already states for 3D tilesets,
for the same reason and with the same failure mode if it is got wrong: a server
that fetches whatever URL a remote document names is an open proxy wearing an
allowlist. The test is on the RESOLVED absolute URL rather than on the raw
text, because ``a/../../../etc/x.pbf`` reads as a relative path and is three
levels above one, and ``//other.example/x.pbf`` reads as relative and is
another host.

WHERE THIS DIFFERS FROM THE 3D PROXY: THE PIN IS THE HOST
----------------------------------------------------------
A 3D tile set is pinned to the directory its root tileset sits in. A hosted
MapLibre style cannot be, and every real one proves it: OpenFreeMap's Liberty
style is at ``/styles/liberty`` while its fonts, sprites and tiles sit at
``/fonts/``, ``/sprites/`` and ``/planet`` -- siblings ABOVE the style's own
directory. That is not one vendor's quirk. It is the normal shape of a
published style, because a style is a document that COMPOSES assets rather than
a bundle that contains them. Under a directory pin all three are refused, the
pane gets a valid style document naming nothing, and that renders as a blank
map which reports no error at all. A rule that makes the feature impossible
does not survive being read by someone in a hurry; it gets deleted later, by
someone with less context than whoever wrote it.

So a style is pinned to its HOST. Three things carry the weight the directory
pin is no longer carrying, and none of them may be relaxed:

1. THE PROJECT'S EGRESS ALLOWLIST IS THE REAL CONTROL. Host pinning only widens
   what may be fetched from a host the project has ALREADY allowlisted; nothing
   here lets a request reach a host no operator named.
2. EACH ROUTE'S SUFFIX ALLOWLIST IS EXPLICIT AND ITS OWN, never a prefix test,
   and the response's declared content type is checked against an explicit set
   as well, so the path shape and the payload class are both constrained.
3. Scheme, host and port are exact, every remainder is normalised, and a
   remainder that would rebuild into another authority is refused.

WHAT THE WIDENING COSTS, AND THE DEPLOYMENT CONSTRAINT IT IMPOSES
------------------------------------------------------------------
Pinning to a host lets this proxy read ANYTHING on that host whose path matches
an allowed suffix. On a public tile CDN that costs nothing: every byte it
serves is already public, and a viewer could fetch it directly without us.

It is NOT nothing on a host that also serves private content. There the same
rule turns a style setting into a read of any ``.json``, ``.png`` or ``.pbf``
on that host, for anyone who passes ``viewer``.

So this is a constraint on deployment rather than a footnote: NEVER POINT A
STYLE AT A HOST THAT SERVES BOTH PUBLIC MAP ASSETS AND PRIVATE CONTENT. A tile
CDN is the supported shape. A shared application host that also happens to
serve tiles is not, and the way to serve tiles from one is to give them a host
of their own.

A URL THAT FAILS IS REMOVED, NEVER FORWARDED. What is removed differs by field,
because MapLibre's tolerance differs by field: a style with no ``glyphs`` draws
without labels, but a LAYER whose ``source`` does not exist is a hard style
validation error that renders nothing at all. So dropping a source drops the
layers that referenced it, and that pairing is the difference between a map
missing one overlay and a blank canvas.

WHY PLACEHOLDERS SURVIVE HERE AND ARE REFUSED IN THE 3D PROXY
-------------------------------------------------------------
``{z}/{x}/{y}`` and ``{fontstack}/{range}`` are expanded by the CLIENT, so the
rewritten URL has to reach the browser with its braces intact and unencoded, or
MapLibre substitutes nothing and every tile request asks for a literal ``{z}``.
That is safe here and is not a hole: the placeholder is expanded into a path
segment that comes back to this proxy, where the resulting remainder is
re-resolved against the same host as any other client-supplied path.
A placeholder in the HOST is refused outright, because a host that is not
knowable at configuration time cannot be in a project's egress allowlist, which
is the whole authorisation model for this route family.
"""

from __future__ import annotations

import posixpath
from typing import Any, Mapping
from urllib.parse import quote, urljoin, urlsplit

BASEMAP_STYLE_URL_ENV_PREFIX = "LODGE_BASEMAP_STYLE_URL"

# What a style document itself must end in, and what a TileJSON document named
# by a source's ``url`` must end in. The same suffix for both because both are
# JSON documents this proxy PARSES and rewrites rather than relays.
BASEMAP_STYLE_DOCUMENT_SUFFIX = ".json"

# Tile extensions the proxy will serve for a document-configured style. Closed
# on purpose: the host pin bounds WHICH host may be read and this bounds which
# files on it, so a style hosted beside a deployment manifest cannot be used to
# read that manifest through the tile route.
BASEMAP_STYLE_TILE_SUFFIXES = (".pbf", ".mvt", ".png", ".jpg", ".jpeg", ".webp")
# A glyph range is always a protobuf. One suffix, not a family.
BASEMAP_STYLE_GLYPH_SUFFIX = ".pbf"
# An icon sheet is an index and an image. MapLibre appends the extension and
# the pixel-ratio marker itself, which is why the rewritten ``sprite`` value is
# extensionless and only the request that follows carries one.
BASEMAP_STYLE_SPRITE_SUFFIXES = (".json", ".png")


class BasemapStyleConfigError(ValueError):
    """A configured style document cannot be served as configured."""


class BasemapStyleUriError(ValueError):
    """A URL inside a style document resolves somewhere the proxy will not go."""


def basemap_style_urls_from_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Return configured style-document URLs keyed by environment suffix.

    There is deliberately no unsuffixed fallback. A style names itself, and a
    catch-all would answer for every name matching the route's style pattern --
    the failure ``_basemap_template`` documents at length, where one style's
    tiles were served under another style's name and token.
    """

    values: dict[str, str] = {}
    for name, value in environ.items():
        if not name.startswith(BASEMAP_STYLE_URL_ENV_PREFIX):
            continue
        suffix = name[len(BASEMAP_STYLE_URL_ENV_PREFIX) :]
        if not suffix.startswith("_"):
            continue
        text = (value or "").strip()
        if text:
            values[suffix.lstrip("_")] = text
    return values


def is_basemap_style_document_path(path: str) -> bool:
    """Whether a path names a JSON document rather than an asset file.

    A style document and a TileJSON are commonly served WITHOUT an extension --
    OpenFreeMap's style is ``/styles/liberty`` and its TileJSON is ``/planet``
    -- so "ends in .json" is not the test. What the document routes must
    exclude is an ASSET being fetched through a route that parses and rewrites
    JSON, so the rule is stated the other way round: a path with no extension,
    or with ``.json``, is a document; a path carrying any other extension is
    not.
    """

    last = path.rsplit("/", 1)[-1]
    return "." not in last or last.lower().endswith(BASEMAP_STYLE_DOCUMENT_SUFFIX)


def validate_basemap_style_url(url: str) -> str:
    """Validate a style-document URL and return the host it names.

    THE PIN IS THE HOST, NOT A DIRECTORY, and that is a deliberate difference
    from the 3D tileset proxy, which pins a set to the directory its root
    tileset sits in. Every hosted MapLibre style breaks that rule by design:
    OpenFreeMap's Liberty style is at ``/styles/liberty`` while its fonts are
    at ``/fonts/``, its sprites at ``/sprites/`` and its tiles at ``/planet``
    -- all siblings ABOVE the style's own directory. A directory pin serves
    none of them, so a proxy holding that rule returns a valid style document
    with no sources, no glyphs and no sprite: a blank map.

    What still bounds this, and what an operator is relying on:

    * the host is exact, is fixed at configuration time, and must be in the
      project's egress allowlist before anything is fetched -- that allowlist,
      not this function, is the real control;
    * the scheme is https and the port is the configured one;
    * every remainder is normalised, so nothing addresses anything but a path
      on that host;
    * each route admits only its own suffixes and checks the declared content
      type against its own explicit set, so the readable surface is tiles,
      glyph ranges, sprite sheets and JSON documents rather than any file.

    THE DEPLOYMENT CONSTRAINT THIS IMPOSES, which the module docstring states in
    full: a host pin lets this proxy read anything on that host matching an
    allowed suffix. On a public tile CDN that is nothing, because every byte is
    already public. On a host that also serves private content it is not
    nothing, so never point a style at a host that does both.
    """

    parsed = urlsplit(url)
    if parsed.scheme != "https":
        raise BasemapStyleConfigError(
            f"basemap style URL must be https, got {parsed.scheme or 'none'}"
        )
    if "{" in url or "}" in url:
        # A placeholder means the host or the path is not knowable at config
        # time, and a host that is not knowable at config time cannot be put in
        # a project's egress allowlist.
        raise BasemapStyleConfigError("basemap style URL must not contain a placeholder")
    if parsed.query or parsed.fragment:
        raise BasemapStyleConfigError(
            "basemap style URL must carry no query or fragment; a signed or "
            "versioned style cannot be re-derived for the assets it names"
        )
    host = parsed.hostname or ""
    if not host:
        raise BasemapStyleConfigError("basemap style URL has no hostname")
    path = posixpath.normpath(parsed.path or "/")
    if path == "/" or parsed.path.endswith("/"):
        raise BasemapStyleConfigError(
            f"basemap style URL must name a document, not a directory, got {parsed.path!r}"
        )
    if not is_basemap_style_document_path(path):
        raise BasemapStyleConfigError(
            f"basemap style URL must name a JSON document, got {parsed.path!r}"
        )
    return host


def basemap_style_relative_path(url: str) -> str:
    """The style document's own path, as the remainder that addresses it here.

    The pane asks for the style through the proxy like any other document, so
    the one thing it needs from the configuration is which remainder addresses
    it. Derived here so the route and the pane never disagree.
    """

    validate_basemap_style_url(url)
    return posixpath.normpath(urlsplit(url).path).lstrip("/")


def resolve_basemap_style_child(*, base_url: str, uri: str, host: str) -> str:
    """Resolve one URL found in a style document to its remainder on ``host``.

    ``base_url`` is the UPSTREAM url of the document the value was found in, so
    a TileJSON resolves its own tile templates relative to itself exactly as a
    client would have. Everything else here is the refusal:

    * https only, on the configured host and port -- a scheme-relative
      ``//other.example/x`` and an absolute ``https://other.example/x`` both
      land here and are both refused;
    * ``posixpath.normpath`` collapses ``..``, so a remainder always names a
      path ON the host and never anything above it;
    * a query or fragment is refused outright rather than forwarded, because a
      query the proxy does not understand is either a signature it would be
      blindly replaying or a parameter it cannot key a cache on;
    * a brace in the AUTHORITY is refused, while braces in the path survive:
      the client expands the latter into a path segment that comes back here,
      and there is no such round trip for a host.

    Raises :class:`BasemapStyleUriError` with a reason for the server log. The
    reason is not for the client: which host a deployment draws from is
    topology.
    """

    if not uri or not uri.strip():
        raise BasemapStyleUriError("empty url")
    candidate = uri.strip()
    resolved = urlsplit(urljoin(base_url, candidate))
    if resolved.scheme != "https":
        raise BasemapStyleUriError(f"url is not https: {resolved.scheme or 'none'}")
    if resolved.query or resolved.fragment:
        raise BasemapStyleUriError("url carries a query or fragment")
    if "{" in resolved.netloc or "}" in resolved.netloc:
        raise BasemapStyleUriError("url puts a placeholder in its host")
    base = urlsplit(base_url)
    if (resolved.hostname or "").lower().rstrip(".") != host.lower().rstrip("."):
        raise BasemapStyleUriError("url leaves the configured host")
    if resolved.port != base.port:
        raise BasemapStyleUriError("url leaves the configured port")
    remainder = posixpath.normpath(resolved.path or "/").lstrip("/")
    if not remainder:
        raise BasemapStyleUriError("url addresses the host itself")
    return remainder


def basemap_style_upstream_url(*, host: str, port: int | None, remainder: str) -> str:
    """Rebuild the upstream URL for a remainder the proxy was asked for.

    The inverse of :func:`resolve_basemap_style_child`, and deliberately
    re-checked the same way: a remainder arrives from the CLIENT on every
    serving route -- MapLibre expanded a placeholder to produce it -- so it has
    had every opportunity to acquire a ``..`` since the server emitted the
    template it came from. ``normpath`` is what collapses one, and the result is
    required to still be a path on this host rather than an authority: a
    remainder beginning ``//`` would otherwise rebuild into a URL naming a
    different host entirely.

    Braces are NOT in the safe set here. A remainder still holding one is a
    client that failed to expand a placeholder, and passing it upstream would
    ask a tile host for a file called ``{z}``; percent-encoded, it reads in a
    log as what it is.
    """

    if not remainder or remainder.startswith("/"):
        raise BasemapStyleUriError("empty or absolute asset path")
    path = posixpath.normpath(f"/{remainder}")
    if not path.startswith("/") or path.startswith("//") or path == "/":
        raise BasemapStyleUriError("asset path does not name a file on the configured host")
    authority = f"{host}:{port}" if port else host
    # ``@`` and ``,`` are legal in a path segment and are LOAD-BEARING here:
    # a sprite is requested as ``sprite@2x.png`` and a glyph range names its
    # font stack as ``Noto Sans Regular,Arial Unicode MS Regular``. Encoded,
    # both address a file no tile host has.
    return f"https://{authority}{quote(path, safe='/@,')}"


def _proxy_url(proxy_base: str, kind: str, remainder: str) -> str:
    """Address a remainder through this proxy under one of its asset routes.

    ``{`` and ``}`` are in the safe set because MapLibre substitutes literal
    braces and would not recognise ``%7Bz%7D``: percent-encoding them here is a
    map that requests one tile called ``{z}`` and draws nothing.
    """

    return f"{proxy_base}/{kind}/{quote(remainder, safe='/{}')}"


def _strip_upstream_attribution(document: dict, *, kind: str) -> None:
    """Drop every attribution string the upstream document carries.

    MapLibre renders source attribution straight into the attribution control
    with ``innerHTML``. On the 5.x line this pane is pinned to, its attribute
    sanitiser walks a live ``NamedNodeMap`` while removing from it, so two
    adjacent ``on*`` handlers let the second one through
    (GHSA-jrc7-96c5-q579). The strings arrive from the configured style host
    over the network, which makes this the one place a third party could put
    HTML in front of every user who opens a map. Only the 6.x line is patched,
    and 6.x removed the ``Map.transform`` the deck overlay reads, which is why
    the pin exists.

    Removing the strings costs no licence obligation. The pane computes the
    credits OpenStreetMap and OpenFreeMap require from its own constants and
    mounts them itself (``geoMapAttribution.missingRequiredAttribution``); it
    was written to do so for a style whose sources declare none, which is what
    every served document now is. So the control only ever renders strings this
    repository authored, and the vulnerable path has no input.
    """

    if kind == "style":
        sources = document.get("sources")
        if isinstance(sources, dict):
            for source in sources.values():
                if isinstance(source, dict):
                    source.pop("attribution", None)
    else:
        document.pop("attribution", None)


def rewrite_basemap_style(
    document: object,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
) -> list[str]:
    """Rewrite every URL a style document names to address this proxy.

    Mutates ``document`` in place and returns the refusal reasons for what it
    dropped, so the caller can log them once with a count rather than per URL.

    After this returns, no value the browser would FETCH names a third-party
    host, and no source carries an attribution string: those are the one input
    MapLibre renders as HTML, and the pane supplies the licence credits itself
    (see ``_strip_upstream_attribution``).
    """

    reasons: list[str] = []
    if not isinstance(document, dict):
        return reasons
    _strip_upstream_attribution(document, kind="style")

    glyphs = document.get("glyphs")
    if isinstance(glyphs, str):
        rewritten = _rewrite_value(
            glyphs,
            kind="glyphs",
            base_url=base_url,
            host=host,
            proxy_base=proxy_base,
            reasons=reasons,
        )
        if rewritten is None:
            # A style with no glyphs draws its geometry and no labels, which is
            # a readable map. Left pointing upstream it would be the browser
            # fetching from a font host on the first label.
            document.pop("glyphs", None)
        else:
            document["glyphs"] = rewritten
    elif glyphs is not None:
        document.pop("glyphs", None)
        reasons.append("glyphs was not a string")

    _rewrite_sprite(
        document,
        base_url=base_url,
        host=host,
        proxy_base=proxy_base,
        reasons=reasons,
    )

    dropped = _rewrite_sources(
        document,
        base_url=base_url,
        host=host,
        proxy_base=proxy_base,
        reasons=reasons,
    )
    if dropped:
        _drop_layers_of(document, dropped, reasons=reasons)
    return reasons


def rewrite_basemap_tilejson(
    document: object,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
) -> list[str]:
    """Rewrite the tile templates a TileJSON document names.

    A source's ``url`` points at one of these, and its ``tiles`` array is the
    second level of the same escape the style rewriting closes: relayed
    unchanged, the browser reads the templates out of it and fetches straight
    from the tile host, and the style rewriting above would have bought
    nothing.
    """

    reasons: list[str] = []
    if not isinstance(document, dict):
        return reasons
    _strip_upstream_attribution(document, kind="tilejson")
    tiles = _rewrite_tile_templates(
        document.get("tiles"),
        base_url=base_url,
        host=host,
        proxy_base=proxy_base,
        reasons=reasons,
    )
    if tiles:
        document["tiles"] = tiles
    else:
        # A TileJSON with no servable template is not a source that draws
        # nothing -- it is a source MapLibre will try to read and fail on, so
        # the key is removed and the document says plainly that it has none.
        document.pop("tiles", None)
    return reasons


# What each asset route will actually serve, keyed by the route the rewriting
# sends a value to. Checked HERE as well as at the route, so a value the route
# would refuse is dropped while the document is being built rather than emitted
# and 422'd later -- a dropped icon is visible to an operator in one log line,
# where a broken request is visible only in a browser console.
#
# ``sprite`` has no entry because a sprite URL is deliberately extensionless:
# MapLibre appends ``.json``, ``.png`` and the ``@2x`` marker itself, and only
# the request that follows can be checked against a suffix.
#
# ``tilejson`` has no entry either, and is checked by shape instead: the
# TileJSON a source names is as often extensionless as not -- OpenFreeMap's is
# ``/planet`` -- so a suffix list would drop the very reference the map is built
# on. ``is_basemap_style_document_path`` is the test that stands in for it.
_KIND_SUFFIXES: dict[str, tuple[str, ...]] = {
    "tiles": BASEMAP_STYLE_TILE_SUFFIXES,
    "glyphs": (BASEMAP_STYLE_GLYPH_SUFFIX,),
}


def _rewrite_value(
    uri: str,
    *,
    kind: str,
    base_url: str,
    host: str,
    proxy_base: str,
    reasons: list[str],
) -> str | None:
    """One URL through the refusal, or None with a reason recorded."""

    try:
        remainder = resolve_basemap_style_child(base_url=base_url, uri=uri, host=host)
    except BasemapStyleUriError as exc:
        reasons.append(f"{kind}: {exc}")
        return None
    suffixes = _KIND_SUFFIXES.get(kind, ())
    if suffixes and not remainder.lower().endswith(suffixes):
        reasons.append(f"{kind}: unsupported suffix: {remainder}")
        return None
    if kind == "tilejson" and not is_basemap_style_document_path(remainder):
        # An asset addressed through the route that PARSES and rewrites JSON.
        # Refused by shape rather than by suffix, because a TileJSON is as
        # often extensionless as it is ``.json``.
        reasons.append(f"{kind}: does not name a JSON document: {remainder}")
        return None
    return _proxy_url(proxy_base, kind, remainder)


def _rewrite_sprite(
    document: dict,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
    reasons: list[str],
) -> None:
    """Rewrite ``sprite``, in both spellings the style spec allows.

    A string is the original form. A list of ``{id, url}`` is the multi-sprite
    form MapLibre added, and a style using it is broken by handling only the
    first: the ids are referenced by ``icon-image`` values elsewhere in the
    document, so a dropped entry is a missing icon rather than a missing sheet.
    """

    sprite = document.get("sprite")
    if isinstance(sprite, str):
        rewritten = _rewrite_value(
            sprite,
            kind="sprite",
            base_url=base_url,
            host=host,
            proxy_base=proxy_base,
            reasons=reasons,
        )
        if rewritten is None:
            document.pop("sprite", None)
        else:
            document["sprite"] = rewritten
        return
    if isinstance(sprite, list):
        kept: list[dict] = []
        for entry in sprite:
            if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
                reasons.append("sprite entry was not an {id, url} object")
                continue
            rewritten = _rewrite_value(
                entry["url"],
                kind="sprite",
                base_url=base_url,
                host=host,
                proxy_base=proxy_base,
                reasons=reasons,
            )
            if rewritten is None:
                continue
            entry["url"] = rewritten
            kept.append(entry)
        if kept:
            document["sprite"] = kept
        else:
            document.pop("sprite", None)
        return
    if sprite is not None:
        document.pop("sprite", None)
        reasons.append("sprite was neither a string nor a list")


def _rewrite_sources(
    document: dict,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
    reasons: list[str],
) -> set[str]:
    """Rewrite every source, returning the names of the ones that were dropped.

    A source is kept only if it still names something the proxy will serve. The
    names come back to the caller because a layer pointing at a source that is
    no longer there is not a missing overlay -- MapLibre rejects the whole style
    and the pane draws nothing.
    """

    sources = document.get("sources")
    if not isinstance(sources, dict):
        if sources is not None:
            document.pop("sources", None)
            reasons.append("sources was not an object")
        return set()

    dropped: set[str] = set()
    for name, source in list(sources.items()):
        if not isinstance(source, dict):
            reasons.append(f"source {name}: not an object")
            del sources[name]
            dropped.add(name)
            continue
        if _rewrite_one_source(
            source,
            base_url=base_url,
            host=host,
            proxy_base=proxy_base,
            name=str(name),
            reasons=reasons,
        ):
            continue
        del sources[name]
        dropped.add(str(name))
    return dropped


def _rewrite_one_source(
    source: dict,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
    name: str,
    reasons: list[str],
) -> bool:
    """Point one source at the proxy. False means "drop this source".

    Branched on the DECLARED type rather than on which keys happen to be
    present, because the same key means different things across the types: a
    vector source's ``url`` names a TileJSON document that itself names tile
    templates, and an image source's ``url`` names a single PNG. Sending the
    second to the TileJSON route would relay an image as a document, and
    sending the first to the tile route would hand the browser a document full
    of upstream templates -- the second-level escape the rewriting exists to
    close.

    A source with a type this function does not know is DROPPED. An unfamiliar
    type is an unfamiliar set of URL-bearing keys, and passing one through
    unexamined is precisely how a value reaches the browser still naming a tile
    host.
    """

    kind = source.get("type")
    if kind in ("vector", "raster", "raster-dem"):
        return _rewrite_tiled_source(
            source,
            base_url=base_url,
            host=host,
            proxy_base=proxy_base,
            name=name,
            reasons=reasons,
        )
    if kind == "geojson":
        data = source.get("data")
        if isinstance(data, (dict, list)):
            # Inline GeoJSON travels inside the document this proxy already
            # fetched, so there is nothing left for the browser to request.
            return True
        # A GeoJSON URL. No route here serves one, and relaying arbitrary JSON
        # is a wider surface than this pane needs.
        reasons.append(f"source {name}: geojson data url is not served by this proxy")
        return False
    if kind in ("image", "video"):
        # ``image`` carries one ``url``, ``video`` a list of ``urls``, and both
        # are media files served by the tile route. Every entry has to survive:
        # a video missing a frame source plays the wrong frames, and an image
        # overlay without its image is a georeferenced blank.
        media = "url" if kind == "image" else "urls"
        value = source.get(media)
        entries = [value] if isinstance(value, str) else value
        if not isinstance(entries, list) or not entries:
            reasons.append(f"source {name}: {kind} source names no media url")
            return False
        rewritten: list[str] = []
        for entry in entries:
            if not isinstance(entry, str):
                reasons.append(f"source {name}: media url was not a string")
                return False
            one = _rewrite_value(
                entry,
                kind="tiles",
                base_url=base_url,
                host=host,
                proxy_base=proxy_base,
                reasons=reasons,
            )
            if one is None:
                return False
            rewritten.append(one)
        source[media] = rewritten[0] if kind == "image" else rewritten
        return True
    reasons.append(f"source {name}: unsupported source type {kind!r}")
    return False


def _rewrite_tiled_source(
    source: dict,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
    name: str,
    reasons: list[str],
) -> bool:
    """Rewrite a vector, raster or raster-dem source. False means drop it.

    Such a source names its pyramid either indirectly through a TileJSON
    ``url`` or directly through ``tiles``, and the style spec allows both at
    once. Either surviving is enough to keep the source; neither surviving
    means MapLibre would have a source it cannot load, which is worse than not
    having the source at all.
    """

    kept_any = False

    url = source.get("url")
    if isinstance(url, str):
        rewritten = _rewrite_value(
            url,
            kind="tilejson",
            base_url=base_url,
            host=host,
            proxy_base=proxy_base,
            reasons=reasons,
        )
        if rewritten is None:
            source.pop("url", None)
        else:
            source["url"] = rewritten
            kept_any = True
    elif url is not None:
        source.pop("url", None)
        reasons.append(f"source {name}: url was not a string")

    tiles = _rewrite_tile_templates(
        source.get("tiles"),
        base_url=base_url,
        host=host,
        proxy_base=proxy_base,
        reasons=reasons,
    )
    if tiles:
        source["tiles"] = tiles
        kept_any = True
    else:
        source.pop("tiles", None)

    if not kept_any:
        reasons.append(f"source {name}: nothing servable left after rewriting")
    return kept_any


def _rewrite_tile_templates(
    tiles: Any,
    *,
    base_url: str,
    host: str,
    proxy_base: str,
    reasons: list[str],
) -> list[str]:
    """Rewrite a ``tiles`` array, keeping only the templates that survive."""

    if not isinstance(tiles, list):
        if tiles is not None:
            reasons.append("tiles was not an array")
        return []
    kept: list[str] = []
    for template in tiles:
        if not isinstance(template, str):
            reasons.append("tile template was not a string")
            continue
        rewritten = _rewrite_value(
            template,
            kind="tiles",
            base_url=base_url,
            host=host,
            proxy_base=proxy_base,
            reasons=reasons,
        )
        if rewritten is not None:
            kept.append(rewritten)
    return kept


def _drop_layers_of(document: dict, dropped: set[str], *, reasons: list[str]) -> None:
    """Remove every layer that referenced a source this walk dropped.

    Not tidiness. MapLibre treats a layer naming an absent source as a style
    validation error and renders NOTHING, so leaving them behind turns one
    refused URL into a blank pane.

    ``terrain`` is checked for the same reason: it names a source by id at the
    top level, and a terrain block pointing at a source that is gone fails the
    same way.
    """

    layers = document.get("layers")
    if isinstance(layers, list):
        kept = [
            layer
            for layer in layers
            if not (isinstance(layer, dict) and layer.get("source") in dropped)
        ]
        if len(kept) != len(layers):
            reasons.append(f"{len(layers) - len(kept)} layers referenced a dropped source")
        document["layers"] = kept

    terrain = document.get("terrain")
    if isinstance(terrain, dict) and terrain.get("source") in dropped:
        document.pop("terrain", None)
        reasons.append("terrain referenced a dropped source")


__all__ = [
    "BASEMAP_STYLE_DOCUMENT_SUFFIX",
    "BASEMAP_STYLE_GLYPH_SUFFIX",
    "BASEMAP_STYLE_SPRITE_SUFFIXES",
    "BASEMAP_STYLE_TILE_SUFFIXES",
    "BASEMAP_STYLE_URL_ENV_PREFIX",
    "BasemapStyleConfigError",
    "BasemapStyleUriError",
    "basemap_style_relative_path",
    "basemap_style_upstream_url",
    "basemap_style_urls_from_environ",
    "resolve_basemap_style_child",
    "rewrite_basemap_style",
    "rewrite_basemap_tilejson",
    "validate_basemap_style_url",
]
