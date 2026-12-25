"""Ground elevation for a placed entity, sampled from the configured terrain source.

WHY THIS IS A STORED FACT AND NOT A CLIENT QUERY
-------------------------------------------------
deck.gl draws every mark on ONE plane, at the terrain height under the CAMERA
CENTRE, so a facility standing on relief is drawn at the wrong height -- measured
live at Golden CO, zoom 15, pitch 55: 174 m of relief across the viewport, worst
case 160.5 m of error, 34.5 px on screen. The fix needs the height of the ground
UNDER EACH MARK.

The obvious client-side answer, asking MapLibre for the terrain height per mark,
is the wrong one and is worth naming so nobody reaches for it later. That value
depends on which DEM tiles the browser has decoded at that instant, so the same
facility sits at different heights at different zooms and MOVES as tiles arrive.
An entity whose position depends on cache state is worse than one uniformly
wrong: a uniform error is explicable and a fluctuating one is not.

So elevation is resolved server side, once, from the deployment's own configured
terrain source, and stored beside the coordinates it belongs to. It is a fact
about the world, and nothing about a camera, a viewport or a client's cache may
change it.

THE UNITS, STATED ONCE: METRES ABOVE SEA LEVEL, orthometric, exactly as the
source published them. Terrarium and Mapbox Terrain-RGB both encode height
above sea level rather than above the ellipsoid, and nothing here converts
between the two. A consumer that assumed ellipsoidal would sit about 30 m out
over most of North America -- smoothly and plausibly, which is the shape of
error this module is built to refuse.

THE THREE THINGS THAT MAKE IT A FACT RATHER THAN A NUMBER
----------------------------------------------------------
1. THE ENCODING IS DECLARED, NEVER SNIFFED. Terrarium and Mapbox Terrain-RGB are
   both 8-bit RGB PNGs of identical shape and there is no byte that distinguishes
   them. Decoding one with the other's formula does not fail: it returns metres,
   silently, off by hundreds of kilometres, and something downstream draws them.
   The operator who chose the source declares it, exactly as the basemap route
   requires. (The formulas themselves fail the other way -- a typo inside one
   yields heights that look entirely reasonable -- which is why their tests pin
   known values rather than ranges.)
2. THE SAMPLE ZOOM IS DECLARED, NEVER CHOSEN PER CALL. A DEM tile is an average
   over its own resolution, so the same point sampled at two zooms is two
   different numbers. Sampling at the source's declared maximum zoom makes the
   answer reproducible; letting it vary with anything would mean the same
   facility got different elevations on different runs and the column would stop
   being a fact.

   THIS IS ALSO THE CEILING ON THE FEATURE'S ACCURACY, and it is worth knowing
   before someone rediscovers it by comparing two numbers that both look right.
   The client draws its hillside from whatever DEM tiles are resident at the
   CURRENT camera zoom, and a coarser tile smooths a ridge; this samples the same
   source at its deepest zoom. So the two disagree on steep ground -- measured
   live at one mark: 293.31 m here against 259.5 m from the client's mesh, 34 m
   apart, which drew that mark 5.11 px off the rendered hillside while four
   neighbours were sub-pixel. Neither number is wrong and nothing here can fix
   it: a mark sits where the SERVER says the ground is, and the client draws
   where its current mesh says it is. It reads as marks floating or sinking on
   steep ground, worst at low zoom where the client's mesh is coarsest. Sampling
   at a shallower zoom would trade accuracy everywhere for agreement at one
   camera position, which is a worse trade than the one this makes.
3. UNKNOWN STAYS NULL. No terrain configured, a tile the source does not have, a
   host that is down -- all of them leave NULL rather than 0. Zero is a REAL
   ELEVATION, and a Colorado facility written as 0 is drawn 1,700 m underground
   with nothing to indicate the number was never known.
"""

from __future__ import annotations

import io
import logging
import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

from lodge_egress import EgressError, is_public_http_url
from lodge_egress import fetch as egress_fetch

from backend.config import settings
from backend.config.basemap import (
    BASEMAP_ENCODING_ENV_PREFIX,
    BASEMAP_MAX_ZOOM_ENV_PREFIX,
    BASEMAP_TERRAIN_STYLE,
    basemap_style_env_suffix,
)

logger = logging.getLogger(__name__)

# The Web Mercator latitude limit. Beyond it the projection has no tile, and a
# placement at the pole is clamped to the last row rather than raising: the
# clamp is a 20 km error at 85 degrees on a projection that is already unusable
# there, where the alternative is refusing to place an Arctic facility at all.
MERCATOR_MAX_LATITUDE = 85.05112878

# One DEM tile. Far below the basemap's 2 MB tile cap because these are small
# 8-bit PNGs, and a "DEM" larger than this is not the file we asked for.
MAX_TERRAIN_TILE_BYTES = 1024 * 1024
TERRAIN_FETCH_TIMEOUT_SECONDS = 8.0
# A decoded tile larger than this on a side is refused unread. PIL will happily
# allocate a gigabyte for a small file that says it is 40000 px square, and this
# is a third-party image fetched by a server-side pass.
MAX_TERRAIN_TILE_PIXELS = 4096

# Content types a DEM source may declare. EXPLICIT, never a prefix test, for the
# reason the tile proxy states: these bytes come from a third party and are
# decoded in this process.
TERRAIN_CONTENT_TYPES = frozenset({"image/png", "image/webp"})

_DEFAULT_USER_AGENT = "Lodge/1.0 terrain sampler (+https://joinlodge.com)"

# Decoded tiles held across passes, keyed by (template, z, x, y). A metro's
# facilities land in a handful of tiles, and the placement pass for one type
# runs many times as an operator edits, so the reuse is high. Bounded in BYTES
# rather than entries because a 512 px tile is four times a 256 px one.
_TILE_CACHE_BYTES = 32 * 1024 * 1024
_tile_cache: "OrderedDict[tuple[str, int, int, int], _TileOutcome]" = OrderedDict()
_tile_cache_bytes = 0

# How long an UNAVAILABLE tile is remembered. Long enough that a DEM host being
# down does not cost an 8-second timeout on every entity write for the length of
# the outage -- ``sync_entity_property_values`` runs on every entity create, so
# without this a five-minute outage would add eight seconds to each of them --
# and short enough that the source is retried while an operator is still
# watching. A successful or absent tile is cached without expiry, because both
# are facts about the source rather than about its health right now.
_TILE_UNAVAILABLE_TTL_SECONDS = 60.0


@dataclass(frozen=True)
class _DecodedTile:
    """One DEM tile's pixels, as raw RGB triples."""

    width: int
    height: int
    rgb: bytes

    def pixel(self, fx: float, fy: float) -> tuple[int, int, int]:
        """The RGB triple at fractional position ``(fx, fy)`` within the tile.

        Indexed off the tile's OWN dimensions rather than a configured tile
        size, so a source that serves 512 px tiles under a deployment that
        declared 256 is sampled correctly instead of reading a point a quarter
        of the way into the tile it meant.
        """

        x = min(int(fx * self.width), self.width - 1)
        y = min(int(fy * self.height), self.height - 1)
        offset = (y * self.width + x) * 3
        return self.rgb[offset], self.rgb[offset + 1], self.rgb[offset + 2]


@dataclass(frozen=True)
class _TileOutcome:
    """What asking the source for one tile produced.

    THE TWO KINDS OF "NO TILE" ARE NOT THE SAME and this type exists to keep
    them apart across the cache. ``available`` False means the source could not
    answer -- it was down, it refused, it sent something that was not an image
    -- and a pass that reads one must degrade rather than record a NULL. A tile
    that is simply absent is ``available`` True with no ``tile``: the source
    answered, and its answer is that there is no elevation there.

    Collapsing the two into a cached ``None`` is a bug with no symptom: the
    first sampler degrades correctly, and every later one reads the cached None,
    believes the source answered, and writes NULL over elevations that were
    known.
    """

    tile: Optional["_DecodedTile"]
    available: bool
    expires_at: float = 0.0

    @property
    def expired(self) -> bool:
        return self.expires_at > 0.0 and self.expires_at <= time.monotonic()


@dataclass(frozen=True)
class TerrainSource:
    """The configured DEM source, resolved once per pass.

    Every field is DECLARED by the operator. There is no default encoding and
    no default zoom, because both have the property that a wrong value produces
    a plausible wrong answer rather than an error.
    """

    template: str
    encoding: str
    zoom: int


def terrarium_metres(red: int, green: int, blue: int) -> float:
    """Mapzen/AWS Terrarium: ``(R * 256 + G + B / 256) - 32768``."""

    return (red * 256 + green + blue / 256) - 32768


def mapbox_rgb_metres(red: int, green: int, blue: int) -> float:
    """Mapbox Terrain-RGB: ``-10000 + (R * 65536 + G * 256 + B) * 0.1``."""

    return -10000 + (red * 65536 + green * 256 + blue) * 0.1


#: The closed set, keyed by the value an operator declares. Adding a scheme here
#: without adding it to ``BASEMAP_TILE_ENCODINGS`` would accept a declaration
#: the basemap route refuses, so the two are deliberately the same words.
_DECODERS = {
    "terrarium": terrarium_metres,
    "rgb": mapbox_rgb_metres,
}


def decode_elevation(encoding: str, pixel: tuple[int, int, int]) -> float:
    """Metres above sea level for one DEM pixel, by the DECLARED encoding.

    Raises :class:`KeyError` for an encoding this module does not implement,
    which is a configuration error the settings validator already refuses. It
    is never guessed: both schemes decode any pixel to SOME number of metres
    and neither reports the other's bytes as invalid, so a guess is silently
    wrong rather than caught.
    """

    return _DECODERS[encoding](*pixel)


def tile_for_lat_lon(lat: float, lon: float, zoom: int) -> tuple[int, int, float, float]:
    """Slippy tile and the fractional position inside it for a point.

    Returns ``(tile_x, tile_y, fx, fy)`` with the fractions in ``[0, 1)``. The
    fractions are deliberately not turned into pixels here: the pixel depends on
    the decoded tile's own size, which is a property of the bytes rather than of
    the configuration.
    """

    clamped_lat = max(-MERCATOR_MAX_LATITUDE, min(MERCATOR_MAX_LATITUDE, lat))
    # Longitude wraps; a facility at 190 degrees is the same place as one at
    # -170 and must not index a tile column that does not exist.
    wrapped_lon = ((lon + 180.0) % 360.0) - 180.0
    scale = 1 << zoom
    x = (wrapped_lon + 180.0) / 360.0 * scale
    # asinh(tan(lat)) is the Mercator y, and is the same value as the more
    # commonly written ln(tan(lat) + sec(lat)) without the cancellation error
    # near the equator.
    y = (1.0 - math.asinh(math.tan(math.radians(clamped_lat))) / math.pi) / 2.0 * scale
    tile_x = min(int(x), scale - 1)
    tile_y = min(max(int(y), 0), scale - 1)
    return tile_x, tile_y, x - tile_x, y - tile_y


def terrain_source_from_settings() -> Optional[TerrainSource]:
    """The configured terrain source, or None when this deployment has none.

    None is a legitimate deployment rather than a failure: every placement gets
    a NULL elevation and the map draws marks on the flat plane it draws today.

    A PARTIAL configuration is also None, and says which variable is missing.
    A template with no declared encoding cannot be decoded without guessing
    between two schemes that both produce plausible landscapes, and a template
    with no declared maximum zoom has no reproducible level to sample at -- both
    are the same class of failure as an unconfigured source, and both are worse
    if answered with a default.
    """

    suffix = basemap_style_env_suffix(BASEMAP_TERRAIN_STYLE)
    template = (settings.basemap_tile_templates.get(suffix) or "").strip()
    if not template:
        return None
    encoding = (settings.basemap_tile_encodings.get(suffix) or "").strip()
    if encoding not in _DECODERS:
        logger.warning(
            "terrain elevation not sampled: %s_%s must declare one of %s",
            BASEMAP_ENCODING_ENV_PREFIX,
            suffix,
            ", ".join(sorted(_DECODERS)),
        )
        return None
    zoom = settings.basemap_tile_max_zooms.get(suffix)
    if zoom is None:
        # Deliberately not defaulted. The sample zoom decides the number, so a
        # default would silently pick the resolution of a fact, and a level the
        # source does not have answers 404 for every tile -- an entire project
        # of NULL elevations whose cause is invisible.
        logger.warning(
            "terrain elevation not sampled: %s_%s must declare the source's deepest zoom",
            BASEMAP_MAX_ZOOM_ENV_PREFIX,
            suffix,
        )
        return None
    return TerrainSource(template=template, encoding=encoding, zoom=zoom)


class GroundElevationSampler:
    """Samples ground elevation for placed entities, one pass's worth.

    Constructed per placement pass and threaded through it, so the tiles a
    metro's facilities share are fetched once rather than once per entity. The
    tile cache behind it outlives the pass, because a DEM tile for a (source,
    z, x, y) is immutable and the next pass over the same city wants the same
    handful of tiles.

    EVERY FAILURE IS A NULL, NOT AN EXCEPTION. This runs inside the transaction
    that writes placements, and a terrain host that is down must not fail an
    ontology write: the coordinates are the placement, and the elevation is an
    enrichment of it. A refusal is logged once per pass with its reason.
    """

    def __init__(self, source: Optional[TerrainSource]) -> None:
        self._source = source
        self._failure_logged = False
        self._degraded = False

    @property
    def configured(self) -> bool:
        return self._source is not None

    @property
    def authoritative(self) -> bool:
        """Whether this pass's answers may be WRITTEN, including its Nones.

        The distinction this property exists for: a None from a sampler that
        reached the source and found no coverage MEANS "no elevation here", and
        a None from a sampler that could not reach the source at all means
        "not known right now". They are the same value and must not have the
        same effect, or a five-minute outage of the DEM host would silently
        erase every elevation in the project and bump ``updated_at`` on every
        row while doing it -- re-running the projection's placement pass over a
        map it had just made worse.

        So a degraded pass writes NO elevation at all rather than writing NULL,
        and the rows keep whatever a healthy pass last established. A tile the
        source genuinely does not have does NOT degrade the pass: that is an
        answer, and NULL is the correct way to record it.
        """

        return self._source is not None and not self._degraded

    def sample(self, lat: Optional[float], lon: Optional[float]) -> Optional[float]:
        """Ground elevation in metres for a point, or None if it is not known."""

        source = self._source
        if source is None or lat is None or lon is None:
            return None
        tile_x, tile_y, fx, fy = tile_for_lat_lon(lat, lon, source.zoom)
        tile = self._tile(source, tile_x, tile_y)
        if tile is None:
            return None
        return decode_elevation(source.encoding, tile.pixel(fx, fy))

    def _tile(self, source: TerrainSource, tile_x: int, tile_y: int) -> Optional[_DecodedTile]:
        """One decoded DEM tile, from the cache or the source.

        A tile the source does not have is remembered for the same reason the
        tile proxy remembers a missing tile: a DEM with sparse coverage answers
        404 for every point outside it, and refetching those once per entity
        would spend the pass on holes in the data.

        A tile that was UNAVAILABLE is remembered too, briefly, and degrades
        every sampler that reads it -- including ones that never issued a fetch
        of their own. That is what keeps a host outage from costing one timeout
        per entity write while still refusing to write NULLs over known values.
        """

        key = (source.template, source.zoom, tile_x, tile_y)
        cached = _tile_cache.get(key)
        if cached is not None and not cached.expired:
            _tile_cache.move_to_end(key)
            if not cached.available:
                self._degrade("terrain source is unavailable; elevations left unchanged")
                return None
            return cached.tile
        outcome = self._fetch_tile(source, tile_x, tile_y)
        _remember_tile(key, outcome)
        return outcome.tile

    def _fetch_tile(self, source: TerrainSource, tile_x: int, tile_y: int) -> _TileOutcome:
        url = (
            source.template.replace("{z}", str(source.zoom))
            .replace("{x}", str(tile_x))
            .replace("{y}", str(tile_y))
        )
        try:
            # The SYNCHRONOUS guarded fetch, which is what ``fetch_public_url``
            # wraps for async callers. This pass is synchronous and runs inside
            # a write transaction, so it calls the guard directly rather than
            # spinning an event loop to reach the same function. The guard is
            # the same one either way: it re-authorises every redirect hop and
            # checks the CONNECTED PEER, which is what stops DNS rebinding.
            result = egress_fetch(
                url,
                authorizer=is_public_http_url,
                timeout_seconds=TERRAIN_FETCH_TIMEOUT_SECONDS,
                max_bytes=MAX_TERRAIN_TILE_BYTES,
                headers={"User-Agent": _terrain_user_agent()},
                reuse_connections=True,
            )
        except EgressError as exc:
            self._degrade("terrain tile refused by the egress guard: %s", exc)
            return _unavailable()
        except Exception as exc:  # noqa: BLE001
            # A host that is down is not a Lodge fault and must not fail the
            # placement write that is holding this transaction open.
            self._degrade("terrain tile fetch failed: %s", type(exc).__name__)
            return _unavailable()
        if 400 <= result.status < 500 and result.status not in (408, 429):
            # THE SOURCE ANSWERED, and its answer is that it has no tile there.
            # A DEM with sparse coverage says this for every point outside its
            # extent, so it is data rather than a fault: the point has no known
            # elevation and NULL records exactly that.
            return _TileOutcome(tile=None, available=True)
        if result.status >= 400 or result.truncated:
            # Everything else is the source being unable to answer right now --
            # 5xx, a rate limit, a body larger than a tile can be. Not data.
            self._degrade("terrain tile unavailable: upstream %s", result.status)
            return _unavailable()
        declared = (result.headers.get("content-type") or "").split(";")[0].strip().lower()
        if declared not in TERRAIN_CONTENT_TYPES:
            self._degrade("terrain source returned %s, which is not a DEM tile", declared)
            return _unavailable()
        return self._decode_tile(result.body)

    def _decode_tile(self, body: bytes) -> _TileOutcome:
        try:
            from PIL import Image

            with Image.open(io.BytesIO(body)) as image:
                if max(image.size) > MAX_TERRAIN_TILE_PIXELS:
                    self._degrade("terrain tile is %sx%s, which is not a tile", *image.size)
                    return _unavailable()
                rgb = image.convert("RGB")
                decoded = _DecodedTile(width=rgb.width, height=rgb.height, rgb=rgb.tobytes())
                return _TileOutcome(tile=decoded, available=True)
        except Exception as exc:  # noqa: BLE001
            self._degrade("terrain tile could not be decoded: %s", type(exc).__name__)
            return _unavailable()

    def _degrade(self, message: str, *args: object) -> None:
        """Mark this pass unable to answer, and say why once.

        Once, not once per entity: a source that is down is down for every
        tile, and a line per placed entity buries the run an operator needs to
        read. Marking the pass degraded is the part that matters -- from here
        the writer stops writing the column rather than writing NULLs over
        elevations a healthy pass established.
        """

        self._degraded = True
        if self._failure_logged:
            return
        self._failure_logged = True
        logger.warning(message, *args)


def sampler_from_settings() -> GroundElevationSampler:
    """The sampler for one placement pass. Unconfigured samples to None."""

    return GroundElevationSampler(terrain_source_from_settings())


def _terrain_user_agent() -> str:
    """Identify this deployment to the DEM host.

    Shares the basemap's variable rather than adding a second one: it is the
    same deployment fetching from the same kind of host, and a usage policy
    that wants a contact wants one contact.
    """

    import os

    configured = os.environ.get("LODGE_BASEMAP_USER_AGENT", "").strip()
    return configured or _DEFAULT_USER_AGENT


def _unavailable() -> _TileOutcome:
    """A tile the source could not answer for, remembered only briefly."""

    return _TileOutcome(
        tile=None,
        available=False,
        expires_at=time.monotonic() + _TILE_UNAVAILABLE_TTL_SECONDS,
    )


def _remember_tile(key: tuple[str, int, int, int], outcome: _TileOutcome) -> None:
    """Hold one tile outcome, evicting least-recently-used entries."""

    global _tile_cache_bytes

    previous = _tile_cache.pop(key, None)
    if previous is not None and previous.tile is not None:
        _tile_cache_bytes -= len(previous.tile.rgb)
    _tile_cache[key] = outcome
    if outcome.tile is not None:
        _tile_cache_bytes += len(outcome.tile.rgb)
    while _tile_cache_bytes > _TILE_CACHE_BYTES and _tile_cache:
        _, evicted = _tile_cache.popitem(last=False)
        if evicted.tile is not None:
            _tile_cache_bytes -= len(evicted.tile.rgb)


def reset_terrain_tile_cache() -> None:
    """Drop the decoded-tile cache. For tests that change configuration."""

    global _tile_cache_bytes

    _tile_cache.clear()
    _tile_cache_bytes = 0


__all__ = [
    "MAX_TERRAIN_TILE_BYTES",
    "MERCATOR_MAX_LATITUDE",
    "GroundElevationSampler",
    "TerrainSource",
    "decode_elevation",
    "mapbox_rgb_metres",
    "reset_terrain_tile_cache",
    "sampler_from_settings",
    "terrain_source_from_settings",
    "terrarium_metres",
    "tile_for_lat_lon",
]
