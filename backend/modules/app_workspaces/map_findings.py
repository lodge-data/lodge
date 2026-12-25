"""Findings for an app that builds its own map instead of embedding Lodge's.

Lodge's map is ``EmbeddedNetworkPane`` from ``@lodge/network``. An agent that
does not know it exists plots coordinates itself (SVG circles over a blank
rectangle) or imports a mapping library the app compiler cannot build. Both
compile or fail quietly, so the write result is where the agent hears about it.
Advisory, like every other source finding.
"""

from __future__ import annotations

import re
from typing import Mapping

from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding

_MAP_LIBRARIES = (
    "leaflet",
    "react-leaflet",
    "mapbox-gl",
    "maplibre-gl",
    "react-map-gl",
    "@react-google-maps/api",
    "@vis.gl/react-google-maps",
    "google-maps-react",
)
_MAP_LIBRARY_IMPORT = re.compile(
    r"""(?:from\s*|import\s*\(?\s*)['"]("""
    + "|".join(re.escape(name) for name in _MAP_LIBRARIES)
    + r""")(?:/[^'"]*)?['"]"""
)
_LODGE_NETWORK_IMPORT = re.compile(r"""['"]@lodge/(?:network|maps)['"]""")
_LATITUDE = re.compile(r"\b(?:latitude|lat)\b", re.IGNORECASE)
_LONGITUDE = re.compile(r"\b(?:longitude|lng|lon)\b", re.IGNORECASE)
_DRAWING_SURFACE = re.compile(r"<(?:svg|canvas)\b")


def map_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """Name each file that maps records without Lodge's map."""

    scripts = {
        path: content for path, content in source_files.items() if path.endswith(SCRIPT_EXTENSIONS)
    }
    uses_lodge_map = any(_LODGE_NETWORK_IMPORT.search(content) for content in scripts.values())
    findings: list[Finding] = []
    for path in sorted(scripts):
        content = scripts[path]
        library = _MAP_LIBRARY_IMPORT.search(content)
        if library:
            findings.append(
                Finding(
                    kind="external_map_library",
                    path=path,
                    message=(
                        f"This file imports {library[1]!r}, which cannot build inside an "
                        "app. Show located records with EmbeddedNetworkPane from "
                        "@lodge/network in its geographic view."
                    ),
                )
            )
        elif (
            not uses_lodge_map
            and _DRAWING_SURFACE.search(content)
            and _LATITUDE.search(content)
            and _LONGITUDE.search(content)
        ):
            findings.append(
                Finding(
                    kind="hand_drawn_map",
                    path=path,
                    message=(
                        "This file draws an SVG or canvas from latitude and longitude, and "
                        "the app never imports @lodge/network. If it is a map, replace it "
                        "with EmbeddedNetworkPane in its geographic view, with a geo_binding "
                        "on the entity types it shows."
                    ),
                )
            )
    return findings


__all__ = ["map_findings"]
