"""3D Tiles environment parsing, URL validation, and child-URI resolution.

Three separable things live here rather than in the route, because all three
are pure functions over strings and the route is where they are hardest to
test: reading the deployment's configured tile sets out of the environment,
deciding whether a configured root URL can be allowlisted at all, and -- the
security core -- deciding whether a child URI found inside a tileset may be
re-emitted through the proxy.

WHY A DIRECTORY PREFIX AND NOT JUST A HOST
------------------------------------------
A 3D tileset is not one file. ``tileset.json`` names child ``content.uri``
values, those children may themselves be tilesets naming further children, and
every one of those URIs is resolved by the CLIENT against the tileset's own
base in the ordinary case. The proxy exists so the client never resolves
anything against a third-party host, which means the server has to resolve them
instead -- and a server that fetches whatever URI a remote document tells it to
is an open proxy wearing an allowlist.

So a configured set is pinned to a host AND to the directory its root tileset
sits in, and every resolved child must still be under that directory after
``posixpath.normpath``. The check is on the RESOLVED absolute URL, never on the
raw ``uri`` text: ``a/../../../etc/x.b3dm`` is under the prefix as a string and
three levels above it as a path, and ``https://other.example/x.b3dm`` is a
perfectly ordinary-looking relative-ish string that ``urljoin`` turns into a
different host entirely.

WHAT IS DELIBERATELY REFUSED
----------------------------
Query strings and fragments on a child URI are refused rather than carried.
The whole reason Cesium Ion and Google Photorealistic 3D Tiles are out of scope
(see the route module's docstring) is that their child URIs are signed with
expiring tokens in the query, and a proxy that faithfully forwards a query it
does not understand is the mechanism by which a "self-hosted only" proxy starts
serving somebody else's signed asset host. A self-hosted conversion output has
no need for one.
"""

from __future__ import annotations

import posixpath
from typing import Mapping
from urllib.parse import quote, urljoin, urlsplit

TILES3D_ROOT_ENV_PREFIX = "LODGE_TILES3D_ROOT_URL"
TILES3D_ENTITY_KEY_ENV_PREFIX = "LODGE_TILES3D_ENTITY_KEY"

# Suffixes a proxied tile CONTENT path may end in. This is the last mile of the
# open-proxy guard: host plus directory prefix already bound which tree may be
# read, and this bounds which files in that tree. Without it a set configured
# against a bucket that also holds, say, a deployment manifest would proxy that
# manifest to any project viewer for the asking.
TILES3D_CONTENT_SUFFIXES = (".b3dm", ".pnts", ".cmpt", ".i3dm", ".glb", ".gltf")
# And what a nested TILESET path may end in. Separate from the above because
# the two are served by different routes with different caps and different
# rewriting: a ``.json`` reached through the content route would be handed to
# the browser unrewritten, which is exactly the second-level escape the
# rewriting exists to prevent.
TILES3D_TILESET_SUFFIX = ".json"


class Tiles3DConfigError(ValueError):
    """A configured 3D Tiles set cannot be served as configured."""


class Tiles3DUriError(ValueError):
    """A URI inside a tileset resolves somewhere the proxy will not go."""


def tiles3d_env_suffix(set_name: str) -> str:
    """Return the environment-variable suffix for a tile set id."""

    return set_name.upper().replace("-", "_")


def _from_environ(environ: Mapping[str, str], prefix: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for name, value in environ.items():
        if not name.startswith(prefix):
            continue
        suffix = name[len(prefix) :]
        # The bare prefix is not a set: unlike the basemap's single-style
        # fallback there is no "default" 3D tile set, because a deployment
        # with one building set still has to name it in the pane's URL.
        if not suffix.startswith("_"):
            continue
        text = (value or "").strip()
        if text:
            values[suffix.lstrip("_")] = text
    return values


def tiles3d_root_urls_from_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Return configured root tileset URLs keyed by environment suffix."""

    return _from_environ(environ, TILES3D_ROOT_ENV_PREFIX)


def tiles3d_entity_keys_from_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Return configured entity-key declarations keyed by environment suffix."""

    return _from_environ(environ, TILES3D_ENTITY_KEY_ENV_PREFIX)


def validate_tiles3d_root_url(url: str) -> tuple[str, str]:
    """Validate a root tileset URL and return its ``(host, directory prefix)``.

    The prefix is the normalised POSIX directory the root tileset sits in, with
    a trailing slash, and it is what every child URI is later required to stay
    under. Returning it from the same function that validates the URL is what
    keeps the two from drifting: there is one reading of where a set lives.
    """

    parsed = urlsplit(url)
    if parsed.scheme != "https":
        raise Tiles3DConfigError(f"3D Tiles root URL must be https, got {parsed.scheme or 'none'}")
    if "{" in url or "}" in url:
        # A placeholder means the host or the path is not knowable at config
        # time, and a host that is not knowable at config time cannot be put in
        # a project's egress allowlist -- which is the whole authorisation
        # model for this route family.
        raise Tiles3DConfigError("3D Tiles root URL must not contain a placeholder")
    if parsed.query or parsed.fragment:
        raise Tiles3DConfigError(
            "3D Tiles root URL must carry no query or fragment; a signed or "
            "versioned root cannot be re-derived for its child tiles"
        )
    host = parsed.hostname or ""
    if not host:
        raise Tiles3DConfigError("3D Tiles root URL has no hostname")
    path = posixpath.normpath(parsed.path or "/")
    if not path.endswith(TILES3D_TILESET_SUFFIX):
        raise Tiles3DConfigError(
            f"3D Tiles root URL must name a {TILES3D_TILESET_SUFFIX} tileset, got {parsed.path!r}"
        )
    directory = path.rsplit("/", 1)[0]
    return host, f"{directory}/" if directory else "/"


def tiles3d_root_relative_path(url: str) -> str:
    """The root tileset's own path RELATIVE to its directory prefix.

    The pane asks for the root through the proxy's ``/tileset/`` route like any
    other tileset, so the one thing it needs from the configuration is which
    remainder addresses it. Deriving it here means the route and the pane never
    disagree about where a set's root is.
    """

    _, prefix = validate_tiles3d_root_url(url)
    path = posixpath.normpath(urlsplit(url).path)
    return path[len(prefix) :]


def _origin(parsed_host: str, parsed_port: int | None) -> tuple[str, int | None]:
    return parsed_host.lower().rstrip("."), parsed_port


def resolve_tiles3d_child(
    *,
    base_url: str,
    uri: str,
    host: str,
    prefix: str,
) -> str:
    """Resolve a child URI and return its remainder under ``prefix``.

    ``base_url`` is the UPSTREAM url of the tileset the URI was found in, so a
    nested tileset resolves its own children relative to itself, exactly as a
    client would have. Everything else here is the refusal:

    * the resolved URL must be https on the configured host and port -- a
      scheme-relative ``//other.example/x`` and an absolute
      ``https://other.example/x`` both land here and are both refused;
    * ``posixpath.normpath`` collapses ``..`` BEFORE the prefix test, which is
      the traversal guard; a string test on ``uri`` would pass
      ``deeper/../../../secrets.b3dm``;
    * a query or fragment is refused outright rather than forwarded.

    Raises :class:`Tiles3DUriError` with a reason for every refusal. The reason
    is for the server log, not for the client: which host a deployment is
    configured against is topology.
    """

    if not uri or not uri.strip():
        raise Tiles3DUriError("empty content uri")
    resolved = urlsplit(urljoin(base_url, uri.strip()))
    if resolved.scheme != "https":
        raise Tiles3DUriError(f"content uri is not https: {resolved.scheme or 'none'}")
    if resolved.query or resolved.fragment:
        raise Tiles3DUriError("content uri carries a query or fragment")
    base = urlsplit(base_url)
    if _origin(resolved.hostname or "", resolved.port) != _origin(host, base.port):
        raise Tiles3DUriError("content uri leaves the configured host")
    path = posixpath.normpath(resolved.path or "/")
    # ``normpath`` drops a trailing slash, so a directory-shaped uri collapses
    # onto its parent and is refused below by the suffix check at the caller
    # rather than silently addressing the prefix itself.
    if not path.startswith(prefix):
        raise Tiles3DUriError("content uri escapes the configured directory")
    remainder = path[len(prefix) :]
    if not remainder:
        raise Tiles3DUriError("content uri addresses the directory itself")
    return remainder


def tiles3d_upstream_url(*, host: str, prefix: str, port: int | None, remainder: str) -> str:
    """Rebuild the upstream URL for a remainder the proxy was asked for.

    The inverse of :func:`resolve_tiles3d_child`, and deliberately re-checked
    the same way: a remainder arrives from the CLIENT on the content and nested
    tileset routes, so it has had every opportunity to acquire a ``..`` since
    the server emitted it.
    """

    if not remainder or remainder.startswith("/"):
        raise Tiles3DUriError("empty or absolute tile path")
    path = posixpath.normpath(f"{prefix}{remainder}")
    if not path.startswith(prefix) or path == prefix.rstrip("/"):
        raise Tiles3DUriError("tile path escapes the configured directory")
    authority = f"{host}:{port}" if port else host
    return f"https://{authority}{quote(path, safe='/')}"


def rewrite_tileset_uris(
    tileset: object,
    *,
    base_url: str,
    host: str,
    prefix: str,
    proxy_base: str,
    max_nodes: int,
    max_depth: int,
) -> list[str]:
    """Rewrite every ``content.uri`` in ``tileset`` to address the proxy.

    Mutates ``tileset`` in place, depth first, and returns the refusal reasons
    for the URIs it dropped so the caller can log them once with a count rather
    than per node.

    A REFUSED URI IS REMOVED, not left pointing upstream. That is the whole
    invariant: after this returns, no string in the document names a host the
    browser could reach. A tile whose content was dropped still renders -- 3D
    Tiles treats a node without content as a pure bounding-volume node and
    draws its children -- so the failure mode is a missing building, never a
    request to a tile host.

    ``max_nodes`` and ``max_depth`` bound the walk. A tileset is a document
    fetched from a third party, and a self-referential or absurdly deep one is
    otherwise an unbounded loop inside a request holding a fetch slot.
    """

    reasons: list[str] = []
    root = tileset.get("root") if isinstance(tileset, dict) else None
    if not isinstance(root, dict):
        return reasons

    visited = 0
    # Explicit stack rather than recursion: a malformed tileset is not bounded
    # by anything else, and the node cap has to be a hard stop rather than a
    # recursion-limit traceback.
    #
    # The walk descends past ``max_depth`` on purpose. The node cap is what
    # bounds the WORK; the depth cap only bounds what is SERVED. Stopping the
    # descent at the depth cap would leave every node below it holding its
    # original upstream uri, which is the disclosure this whole module exists
    # to prevent, hidden behind a limit that reads like a performance guard.
    stack: list[tuple[dict, int]] = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        visited += 1
        if visited > max_nodes:
            # Fail closed. A partially rewritten document is worse than no
            # document: the caller cannot tell which half is safe, and the half
            # that is not names a tile host.
            raise Tiles3DUriError(f"tileset exceeds the {max_nodes} node cap")
        if "implicitTiling" in node:
            # Implicit tiling addresses its subtree files through a TEMPLATE
            # containing {level}/{x}/{y}, which the client expands and fetches
            # itself. There is no finite set of URIs to rewrite, so a tileset
            # that uses it cannot be served under the invariant that the
            # browser never contacts a tile host.
            raise Tiles3DUriError("tileset uses implicit tiling, which cannot be proxied")
        _rewrite_node_contents(
            node,
            base_url=base_url,
            host=host,
            prefix=prefix,
            proxy_base=proxy_base,
            beyond_depth=depth > max_depth,
            reasons=reasons,
        )
        children = node.get("children")
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    stack.append((child, depth + 1))
    return reasons


def _rewrite_node_contents(
    node: dict,
    *,
    base_url: str,
    host: str,
    prefix: str,
    proxy_base: str,
    beyond_depth: bool,
    reasons: list[str],
) -> None:
    """Rewrite or remove every content reference a single node carries.

    A node names its content in one of three ways across the spec versions in
    the wild: ``content.uri`` (1.0), ``content.url`` (pre-1.0, still emitted by
    older converters) and ``contents`` (1.1, an array). All three are handled
    here rather than at the call site, because a version this function does not
    know about is a uri that reaches the browser pointing upstream, and the one
    place to be exhaustive about that is the one that owns the node.
    """

    content = node.get("content")
    if content is not None and not isinstance(content, dict):
        # Not a shape any spec version defines. Dropped rather than passed
        # through, because "unrecognised" and "safe" are not the same thing.
        node.pop("content", None)
        reasons.append("content was not an object")
        content = None
    if isinstance(content, dict):
        rewritten = _rewrite_one_content(
            content,
            base_url=base_url,
            host=host,
            prefix=prefix,
            proxy_base=proxy_base,
            beyond_depth=beyond_depth,
            reasons=reasons,
        )
        if not rewritten:
            node.pop("content", None)

    contents = node.get("contents")
    if contents is not None and not isinstance(contents, list):
        node.pop("contents", None)
        reasons.append("contents was not an array")
        return
    if isinstance(contents, list):
        kept = [
            entry
            for entry in contents
            if isinstance(entry, dict)
            and _rewrite_one_content(
                entry,
                base_url=base_url,
                host=host,
                prefix=prefix,
                proxy_base=proxy_base,
                beyond_depth=beyond_depth,
                reasons=reasons,
            )
        ]
        if kept:
            node["contents"] = kept
        else:
            node.pop("contents", None)


def _rewrite_one_content(
    content: dict,
    *,
    base_url: str,
    host: str,
    prefix: str,
    proxy_base: str,
    beyond_depth: bool,
    reasons: list[str],
) -> bool:
    """Point one content object at the proxy. False means "drop this content".

    Dropping is safe for the model: 3D Tiles treats a node without content as a
    pure bounding-volume node and draws its children, so the worst outcome is a
    missing building rather than a request to a tile host.
    """

    raw = content.get("uri")
    if not isinstance(raw, str):
        raw = content.get("url")
    # Popped unconditionally: a legacy key left behind is a live upstream
    # address sitting beside the rewritten one, and clients that prefer ``url``
    # would follow it.
    content.pop("url", None)
    if not isinstance(raw, str):
        # A content object with no uri at all is a bounding volume the spec
        # allows. Nothing to rewrite, nothing to refuse.
        return True
    if beyond_depth:
        reasons.append("content below the depth cap was dropped")
        return False
    try:
        remainder = resolve_tiles3d_child(base_url=base_url, uri=raw, host=host, prefix=prefix)
    except Tiles3DUriError as exc:
        reasons.append(str(exc))
        return False
    rewritten = _proxy_uri(proxy_base, remainder)
    if rewritten is None:
        reasons.append(f"unsupported content suffix: {remainder}")
        return False
    content["uri"] = rewritten
    return True


def _proxy_uri(proxy_base: str, remainder: str) -> str | None:
    """Address a remainder through this proxy, or ``None`` if it may not be.

    A ``.json`` remainder is routed to ``/tileset/`` rather than ``/content/``
    so a NESTED tileset is fetched, walked and rewritten by the server too. Sent
    to ``/content/`` it would reach the browser as opaque bytes, the client
    would parse it, and every URI inside it would be resolved against the tile
    host -- the second-level escape that makes a one-level rewrite worthless.
    """

    lowered = remainder.lower()
    encoded = quote(remainder, safe="/")
    if lowered.endswith(TILES3D_TILESET_SUFFIX):
        return f"{proxy_base}/tileset/{encoded}"
    if lowered.endswith(TILES3D_CONTENT_SUFFIXES):
        return f"{proxy_base}/content/{encoded}"
    return None


def parse_tiles3d_entity_key(declaration: str) -> dict[str, str]:
    """Parse an entity-key declaration into the shape the pane is handed.

    Two forms, because a conversion pipeline can inject either:

    ``entity_id:<batch property>``
        The batch-table property holds a Lodge entity id verbatim. Nothing is
        looked up; the pick selects that id.

    ``property:<entity type>:<property name>:<batch property>``
        The batch-table property holds a business key -- a site code, a parcel
        id -- and the entity is the one of that type whose named property
        equals it. The lookup is server side, because the client has no index
        over entity properties and must not be handed one.

    Raises :class:`Tiles3DConfigError` on anything else, at config-load time,
    so a typo is a failed boot rather than a building that selects nothing.
    """

    text = (declaration or "").strip()
    if not text:
        raise Tiles3DConfigError("3D Tiles entity key declaration is empty")
    parts = text.split(":")
    if parts[0] == "entity_id":
        if len(parts) != 2 or not parts[1].strip():
            raise Tiles3DConfigError(
                "entity_id declaration must be 'entity_id:<batch table property>'"
            )
        return {"kind": "entity_id", "batch_property": parts[1].strip()}
    if parts[0] == "property":
        if len(parts) != 4 or not all(part.strip() for part in parts[1:]):
            raise Tiles3DConfigError(
                "property declaration must be "
                "'property:<entity type>:<property name>:<batch table property>'"
            )
        return {
            "kind": "property",
            "entity_type": parts[1].strip(),
            "property_name": parts[2].strip(),
            "batch_property": parts[3].strip(),
        }
    raise Tiles3DConfigError(
        f"unknown 3D Tiles entity key kind {parts[0]!r}; expected 'entity_id' or 'property'"
    )


__all__ = [
    "TILES3D_CONTENT_SUFFIXES",
    "TILES3D_ENTITY_KEY_ENV_PREFIX",
    "TILES3D_ROOT_ENV_PREFIX",
    "TILES3D_TILESET_SUFFIX",
    "Tiles3DConfigError",
    "Tiles3DUriError",
    "parse_tiles3d_entity_key",
    "resolve_tiles3d_child",
    "rewrite_tileset_uris",
    "tiles3d_entity_keys_from_environ",
    "tiles3d_env_suffix",
    "tiles3d_root_relative_path",
    "tiles3d_root_urls_from_environ",
    "tiles3d_upstream_url",
    "validate_tiles3d_root_url",
]
