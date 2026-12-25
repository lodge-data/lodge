"""RainViewer precipitation radar: the frame index and its tile URLs.

RainViewer publishes one small JSON index (``weather-maps.json``) naming the
radar frames it currently serves: roughly the past two hours at ten-minute
steps plus a short nowcast, each as an opaque ``path``. A tile is drawn from
``{host}{path}/{size}/{z}/{x}/{y}/{color}/{options}.png``. The index is
re-read every couple of minutes; between reads the frames it named are the
only ones the proxy will fetch, so a request can never point the proxy at a
path the index did not publish.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

from lodge_egress import fetch_public_url

INDEX_URL = "https://api.rainviewer.com/public/weather-maps.json"
#: Hosts this provider is allowed to fetch from. Fixed: the index names
#: ``host`` itself, and a hijacked index must not redirect the proxy.
TILE_HOSTS: frozenset[str] = frozenset({"tilecache.rainviewer.com"})
INDEX_HOSTS: frozenset[str] = frozenset({"api.rainviewer.com"})
ATTRIBUTION = '<a href="https://www.rainviewer.com/" target="_blank" rel="noopener">RainViewer</a>'
LABEL = "Precipitation radar"
TILE_SIZE = 256
#: The deepest level RainViewer actually renders. From z8 up every tile of
#: every frame is one 1,370-byte "Zoom Level Not Supported" placeholder
#: (probed 2026-09-18 over three continents), so a higher cap here paints a
#: grid of those over the map instead of letting MapLibre stretch the z7
#: tile. Keep this at what the upstream serves, not at what the map allows.
MAX_ZOOM = 7
#: RainViewer's "universal blue" colour scheme with smoothing and snow on.
_TILE_STYLE = "2/1_1"
INDEX_TTL_SECONDS = 120.0
FORCE_REFRESH_DEBOUNCE_SECONDS = 5.0
USER_AGENT = "Lodge situational awareness (https://lodgeplatform.com)"


@dataclass(frozen=True)
class RadarFrame:
    #: Frame instant, epoch seconds UTC.
    time: int
    #: The path segment after ``/v2/radar/``: RainViewer's frame id.
    token: str
    #: Whether the frame is a forecast rather than an observation.
    nowcast: bool


@dataclass(frozen=True)
class RadarIndex:
    host: str
    frames: tuple[RadarFrame, ...]
    fetched_at: float

    def frame(self, token: str) -> RadarFrame | None:
        for frame in self.frames:
            if frame.token == token:
                return frame
        return None


def parse_index(payload: Any) -> RadarIndex:
    """The frames an index document names, or ``ValueError`` when it is not
    the document this provider knows how to read."""

    if not isinstance(payload, dict):
        raise ValueError("RainViewer index is not an object")
    host = str(payload.get("host") or "").strip()
    host_name = host.removeprefix("https://").split("/", 1)[0].lower()
    if host_name not in TILE_HOSTS:
        raise ValueError(f"RainViewer index names an unexpected tile host {host!r}")
    radar = payload.get("radar")
    if not isinstance(radar, dict):
        raise ValueError("RainViewer index has no radar section")
    frames: list[RadarFrame] = []
    for key, nowcast in (("past", False), ("nowcast", True)):
        for entry in radar.get(key) or []:
            if not isinstance(entry, dict):
                continue
            path = str(entry.get("path") or "")
            token = path.removeprefix("/v2/radar/")
            moment = entry.get("time")
            if not token or "/" in token or not token.isalnum() or not isinstance(moment, int):
                continue
            frames.append(RadarFrame(time=moment, token=token, nowcast=nowcast))
    frames.sort(key=lambda frame: frame.time)
    return RadarIndex(
        host=f"https://{host_name}", frames=tuple(frames), fetched_at=time.monotonic()
    )


def tile_url(index: RadarIndex, frame: RadarFrame, z: int, x: int, y: int) -> str:
    return f"{index.host}/v2/radar/{frame.token}/{TILE_SIZE}/{z}/{x}/{y}/{_TILE_STYLE}.png"


_cache: RadarIndex | None = None
_lock = asyncio.Lock()


async def current_index(*, force: bool = False) -> RadarIndex:
    """The cached index, re-read after ``INDEX_TTL_SECONDS`` or on demand.

    ``force`` is for a tile request naming a frame the cached index lacks:
    the index may simply have rolled since the client read it, so one
    refresh is worth a fetch before answering 404.
    """

    global _cache
    async with _lock:
        cached = _cache
        age = None if cached is None else time.monotonic() - cached.fetched_at
        fresh = age is not None and age < INDEX_TTL_SECONDS
        if cached is not None and fresh and not force:
            return cached
        if cached is not None and age is not None and age < FORCE_REFRESH_DEBOUNCE_SECONDS:
            # Many tiles for a frame that just rolled off all ask to force a
            # refresh at once; the first refetched moments ago and the rest
            # read that answer instead of queueing more index fetches.
            return cached
        body, _content_type = await fetch_public_url(
            INDEX_URL,
            timeout_seconds=10.0,
            max_bytes=256_000,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        index = parse_index(json.loads(body))
        _cache = index
        return index


def reset_cache_for_tests() -> None:
    global _cache
    _cache = None
