"""Viewport ordinates to the box the geographic loaders receive.

The geographic pane opens on the whole planet, so ``_resolve_bbox`` handling
that camera correctly is the difference between a map and an empty rectangle.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.api.network.graph import _resolve_bbox
from backend.core.network.projections.windows.space import SPACE_LNGLAT, SPACE_PROJECTION


def _geo(min_x: float, min_y: float, max_x: float, max_y: float):
    return _resolve_bbox(
        space=SPACE_LNGLAT,
        min_x=min_x,
        min_y=min_y,
        max_x=max_x,
        max_y=max_y,
    )


def test_the_whole_world_viewport_keeps_its_full_longitude_range() -> None:
    """The camera a geographic pane opens on must match every longitude.

    Wrapping it would not: ``normalize_longitude`` maps both -180 and 180 to
    -180, collapsing the box to zero width so ``geo_x >= -180 AND geo_x <=
    -180`` matches nothing. The pane cannot recover from that on its own --
    with no nodes there are no bounds to fit, so the camera never leaves the
    world view and the map stays empty until the user zooms by hand.
    """

    assert _geo(-180.0, -90.0, 180.0, 90.0) == (-180.0, -90.0, 180.0, 90.0)


def test_a_viewport_wider_than_one_turn_is_still_the_whole_world() -> None:
    """A zoomed-out camera can report more than 360 degrees of span."""

    assert _geo(-400.0, -90.0, 400.0, 90.0) == (-180.0, -90.0, 180.0, 90.0)


def test_an_antimeridian_crossing_viewport_keeps_its_inverted_form() -> None:
    """The wrap is what the geographic predicates expect, and must survive.

    ``min > max`` is how a crossing box is spelled; normalising it into
    ascending order would turn the visible Pacific strip into everything
    except the visible Pacific strip.
    """

    assert _geo(170.0, -10.0, -170.0, 10.0) == (170.0, -10.0, -170.0, 10.0)


def test_a_camera_panned_past_the_antimeridian_is_wrapped() -> None:
    """An unwrapped pan (170 to 190) is an ordinary gesture, not an error."""

    assert _geo(170.0, -10.0, 190.0, 10.0) == (170.0, -10.0, -170.0, 10.0)


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_a_non_finite_ordinate_is_refused_rather_than_crashing(bad: float) -> None:
    """``fmod(inf + 180, 360)`` raises and NaN reaches a ``math.floor``.

    Both used to surface as a 500 on an ordinary query string.
    """

    with pytest.raises(HTTPException) as caught:
        _geo(bad, -10.0, 10.0, 10.0)
    assert caught.value.status_code == 422


def test_the_projection_space_still_normalises_an_inverted_drag() -> None:
    """Layout space has no wrap, so min/max ordering is the right answer."""

    assert _resolve_bbox(
        space=SPACE_PROJECTION,
        min_x=10.0,
        min_y=20.0,
        max_x=-10.0,
        max_y=-20.0,
    ) == (-10.0, -20.0, 10.0, 20.0)
