"""Basemap environment parsing and URL-template validation.

Four families of variable, all keyed by STYLE and all read at config load:

    LODGE_BASEMAP_TILE_TEMPLATE_<STYLE>   where the tiles come from
    LODGE_BASEMAP_TILE_ENCODING_<STYLE>   how elevation bytes are packed
    LODGE_BASEMAP_TILE_MAX_ZOOM_<STYLE>   the deepest level this source has
    LODGE_BASEMAP_TILE_SIZE_<STYLE>       edge length of one tile, in pixels

The last three exist because a tile is not self-describing. Two elevation
schemes -- Mapbox Terrain-RGB and Terrarium -- are both 8-bit RGB PNGs of
identical shape, and decoding one with the other's formula does not fail: it
returns metres, silently, and something downstream draws them. The numbers are
not subtly wrong, they are enormous -- a sea-level Terrarium pixel reads as 828
km up under the Mapbox formula -- but nothing rejects them, so the failure
arrives as a wrong planet rather than as an error. There is no byte to sniff
that tells the two apart, so the encoding is DECLARED by the operator who chose
the source, and a source with no declaration serves no terrain. (Getting one
formula's own arithmetic wrong IS subtle, and yields heights that look entirely
reasonable; that is what the known-value tables in
``tests/unit/test_geo_ground_elevation`` pin.)

The same reasoning is why the tile size and the source's own maximum zoom are
stated rather than probed: a 512px source read as 256px is a map at
half the scale it claims, and asking a source for a level it does not have is a
hole in the map that costs a fetch and a rate-limit token to discover.
"""

from typing import Mapping
from urllib.parse import urlsplit

BASEMAP_TEMPLATE_ENV_PREFIX = "LODGE_BASEMAP_TILE_TEMPLATE"
BASEMAP_ENCODING_ENV_PREFIX = "LODGE_BASEMAP_TILE_ENCODING"
BASEMAP_MAX_ZOOM_ENV_PREFIX = "LODGE_BASEMAP_TILE_MAX_ZOOM"
BASEMAP_TILE_SIZE_ENV_PREFIX = "LODGE_BASEMAP_TILE_SIZE"

# Facility-level detail. Zoom 18 already resolves individual buildings; every
# level above it multiplies the reachable tile space by four for no analytic
# gain on a supply-chain map. Lives here rather than in the route because it is
# the ceiling a configured per-style maximum is validated against, and the
# settings module cannot import the route.
MAX_BASEMAP_ZOOM = 18

# The two elevation packings in use. Both are 8-bit RGB PNGs and neither is
# distinguishable from the other by inspection, which is exactly why this set
# is closed and the choice is the operator's.
#   ``rgb``        Mapbox Terrain-RGB: -10000 + (R * 256 * 256 + G * 256 + B) * 0.1
#   ``terrarium``  Mapzen/AWS Terrain Tiles: (R * 256 + G + B / 256) - 32768
BASEMAP_TILE_ENCODINGS = frozenset({"rgb", "terrarium"})

# The style whose tiles are elevation rather than a picture of the ground. One
# style id, named once, because two consumers depend on it meaning the same
# thing: the tile route refuses to serve it without a declared encoding, and the
# placement pass samples ground elevation from it. A second spelling in either
# place would be a deployment where the map has terrain and the placements have
# no elevation, or the reverse, with nothing to say why.
BASEMAP_TERRAIN_STYLE = "terrain"

# Tile edge lengths a slippy scheme actually uses. Anything else is a typo, and
# a wrong value here is not a visible error -- it is a map drawn at the wrong
# scale, which reads as correct.
BASEMAP_TILE_SIZES = frozenset({256, 512})


def basemap_style_env_suffix(style: str) -> str:
    """Return the environment-variable suffix for a basemap style."""

    return style.upper().replace("-", "_")


def _basemap_style_values_from_environ(environ: Mapping[str, str], prefix: str) -> dict[str, str]:
    """Return one variable family's values, keyed by style suffix.

    The unsuffixed variable keys the empty string, which is how the generic
    ``LODGE_BASEMAP_TILE_TEMPLATE`` reaches the one style that answers for it.
    A name that merely starts with the prefix but continues with something
    other than ``_`` belongs to a different family and is skipped, so
    ``LODGE_BASEMAP_TILE_TEMPLATEX`` is not read as a style called ``X``.
    """

    values: dict[str, str] = {}
    for name, value in environ.items():
        if not name.startswith(prefix):
            continue
        suffix = name[len(prefix) :]
        if suffix and not suffix.startswith("_"):
            continue
        stripped = (value or "").strip()
        if stripped:
            values[suffix.lstrip("_")] = stripped
    return values


def basemap_tile_templates_from_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Return configured tile templates keyed by environment suffix."""

    return _basemap_style_values_from_environ(environ, BASEMAP_TEMPLATE_ENV_PREFIX)


def basemap_tile_encodings_from_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Return declared elevation encodings keyed by environment suffix."""

    return _basemap_style_values_from_environ(environ, BASEMAP_ENCODING_ENV_PREFIX)


def basemap_tile_max_zooms_from_environ(environ: Mapping[str, str]) -> dict[str, int]:
    """Return declared per-style maximum zooms keyed by environment suffix.

    Parsed here rather than left as strings so a typo is a config-load failure
    with the variable's name on it, which is the same treatment the templates
    get and for the same reason: the alternative is a deployment that boots
    fine and draws nothing.
    """

    raw = _basemap_style_values_from_environ(environ, BASEMAP_MAX_ZOOM_ENV_PREFIX)
    return {
        suffix: _parse_int(value, BASEMAP_MAX_ZOOM_ENV_PREFIX, suffix)
        for suffix, value in raw.items()
    }


def basemap_tile_sizes_from_environ(environ: Mapping[str, str]) -> dict[str, int]:
    """Return declared per-style tile sizes keyed by environment suffix."""

    raw = _basemap_style_values_from_environ(environ, BASEMAP_TILE_SIZE_ENV_PREFIX)
    return {
        suffix: _parse_int(value, BASEMAP_TILE_SIZE_ENV_PREFIX, suffix)
        for suffix, value in raw.items()
    }


def _parse_int(value: str, prefix: str, suffix: str) -> int:
    name = prefix + (f"_{suffix}" if suffix else "")
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {value!r}") from exc


def validate_basemap_tile_template(template: str) -> str:
    """Validate a tile URL template and return its fixed HTTPS hostname."""

    if "{s}" in template:
        raise ValueError(
            "basemap template uses a {s} subdomain rotation, which cannot be allowlisted"
        )
    for token in ("{z}", "{x}", "{y}"):
        if token not in template:
            raise ValueError(f"basemap template is missing the {token} placeholder")
    parsed = urlsplit(template)
    if parsed.scheme != "https":
        raise ValueError(f"basemap template must be https, got {parsed.scheme or 'none'}")
    if "{" in parsed.netloc or "}" in parsed.netloc:
        raise ValueError(
            "basemap template puts a placeholder in its host, which cannot be allowlisted"
        )
    host = parsed.hostname or ""
    if not host:
        raise ValueError("basemap template has no hostname")
    return host


def validate_basemap_tile_encoding(encoding: str) -> str:
    """Validate a declared elevation encoding and return it normalised.

    A closed set on purpose. An unrecognised value cannot be treated as "use
    the default", because the two members of the set are indistinguishable in
    the bytes: nothing in a tile says which wrote it, and applying the wrong
    formula returns metres rather than raising, so a guess is not caught
    anywhere downstream.
    """

    normalised = encoding.strip().lower()
    if normalised not in BASEMAP_TILE_ENCODINGS:
        raise ValueError(
            "basemap tile encoding must be "
            + " or ".join(sorted(BASEMAP_TILE_ENCODINGS))
            + f", got {encoding!r}"
        )
    return normalised


def validate_basemap_tile_max_zoom(max_zoom: int) -> int:
    """Validate a declared per-style maximum zoom.

    Bounded above by the proxy's own ceiling, because a source that claims a
    deeper level than the proxy serves is describing tiles no request can ever
    reach, and a deployment is better told that at config load than left with a
    pane that asks for a level every tile 422s.
    """

    if not 0 <= max_zoom <= MAX_BASEMAP_ZOOM:
        raise ValueError(
            f"basemap tile max zoom must be between 0 and {MAX_BASEMAP_ZOOM}, got {max_zoom}"
        )
    return max_zoom


def validate_basemap_tile_size(tile_size: int) -> int:
    """Validate a declared tile edge length in pixels."""

    if tile_size not in BASEMAP_TILE_SIZES:
        raise ValueError(
            "basemap tile size must be "
            + " or ".join(str(size) for size in sorted(BASEMAP_TILE_SIZES))
            + f", got {tile_size}"
        )
    return tile_size
