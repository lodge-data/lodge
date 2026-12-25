"""Map overlays a deployment offers: raster layers drawn on the ground under
the marks, keyed to the replay clock. Configured per deployment the way the
basemap is, from one environment family:

    LODGE_GEO_OVERLAY_<ID>=<provider>

``<ID>`` (lower-cased) is the overlay's id in the pane and the API;
``<provider>`` names the code that knows the upstream's frame index and tile
URLs. Providers are code, not operator URLs, so the proxy's upstream hosts
are fixed constants and never something a request can steer.
"""

from __future__ import annotations

from collections.abc import Mapping

GEO_OVERLAY_ENV_PREFIX = "LODGE_GEO_OVERLAY_"

#: The only provider today: RainViewer's public precipitation radar (past two
#: hours at ten-minute steps, plus a short nowcast).
GEO_OVERLAY_PROVIDER_RAINVIEWER = "rainviewer"
GEO_OVERLAY_PROVIDERS: frozenset[str] = frozenset({GEO_OVERLAY_PROVIDER_RAINVIEWER})


class GeoOverlayConfigError(ValueError):
    """A ``LODGE_GEO_OVERLAY_*`` variable that names something this build
    cannot draw. Raised at config load so the variable's name is on the
    failure, rather than a pane that offers an overlay and draws nothing."""


def geo_overlays_from_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Return ``{overlay_id: provider}`` from the environment family.

    An empty value unsets the overlay (so a compose file can blank one out
    without deleting the line). Ids are lower-cased and must be
    ``[a-z0-9_]`` so they can be path segments without escaping.
    """

    overlays: dict[str, str] = {}
    for name, raw in environ.items():
        if not name.startswith(GEO_OVERLAY_ENV_PREFIX):
            continue
        overlay_id = name[len(GEO_OVERLAY_ENV_PREFIX) :].strip().lower()
        provider = (raw or "").strip().lower()
        if not overlay_id or not provider:
            continue
        if not all(ch.isalnum() or ch == "_" for ch in overlay_id):
            raise GeoOverlayConfigError(
                f"{name}: overlay id {overlay_id!r} must be letters, digits, or underscores"
            )
        if provider not in GEO_OVERLAY_PROVIDERS:
            raise GeoOverlayConfigError(
                f"{name}: provider {provider!r} is not one of {sorted(GEO_OVERLAY_PROVIDERS)!r}"
            )
        overlays[overlay_id] = provider
    return overlays
