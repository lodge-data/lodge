"""The overlay environment family and the RainViewer index reader."""

from __future__ import annotations

import pytest

from backend.config.geo_overlays import GeoOverlayConfigError, geo_overlays_from_environ
from backend.core.geo_overlays import rainviewer


def test_the_family_yields_ids_and_providers_and_blanks_unset() -> None:
    environ = {
        "LODGE_GEO_OVERLAY_RADAR": "rainviewer",
        "LODGE_GEO_OVERLAY_Satellite": "",
        "LODGE_GEO_OVERLAYS_UNRELATED": "x",
        "OTHER": "y",
    }
    assert geo_overlays_from_environ(environ) == {"radar": "rainviewer"}


def test_an_unknown_provider_or_bad_id_fails_at_config_load() -> None:
    with pytest.raises(GeoOverlayConfigError, match="provider"):
        geo_overlays_from_environ({"LODGE_GEO_OVERLAY_RADAR": "nexrad"})
    with pytest.raises(GeoOverlayConfigError, match="overlay id"):
        geo_overlays_from_environ({"LODGE_GEO_OVERLAY_RA-DAR": "rainviewer"})


def test_the_index_reader_keeps_only_well_formed_frames_in_time_order() -> None:
    index = rainviewer.parse_index(
        {
            "host": "https://tilecache.rainviewer.com",
            "radar": {
                "past": [
                    {"time": 1789582800, "path": "/v2/radar/696861d81e77"},
                    {"time": 1789582200, "path": "/v2/radar/2f0a1b"},
                    {"time": "soon", "path": "/v2/radar/bad"},
                    {"time": 1789580000, "path": "/v2/radar/../etc"},
                ],
                "nowcast": [{"time": 1789583400, "path": "/v2/radar/nowcast1"}],
            },
        }
    )
    assert [frame.token for frame in index.frames] == ["2f0a1b", "696861d81e77", "nowcast1"]
    assert index.frames[-1].nowcast is True
    assert index.frame("2f0a1b") is not None and index.frame("nope") is None
    assert (
        rainviewer.tile_url(index, index.frames[0], 5, 8, 11)
        == "https://tilecache.rainviewer.com/v2/radar/2f0a1b/256/5/8/11/2/1_1.png"
    )


def test_the_index_reader_refuses_a_foreign_tile_host() -> None:
    with pytest.raises(ValueError, match="tile host"):
        rainviewer.parse_index({"host": "https://evil.example", "radar": {"past": []}})
