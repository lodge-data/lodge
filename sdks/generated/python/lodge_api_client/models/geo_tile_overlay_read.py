from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.geo_overlay_frame import GeoOverlayFrame
    from ..models.raster_overlay_legend import RasterOverlayLegend


T = TypeVar("T", bound="GeoTileOverlayRead")


@_attrs_define
class GeoTileOverlayRead:
    """A deployment tile pyramid with replay frames.

    Attributes:
        attribution (str):
        draw_order (int):
        frames (list[GeoOverlayFrame]):
        id (str):
        kind (Literal['tiles']):
        label (str):
        max_zoom (int):
        opacity (float):
        provider (str):
        tile_size (int):
        tile_template (str):
        legend (None | RasterOverlayLegend | Unset):
    """

    attribution: str
    draw_order: int
    frames: list[GeoOverlayFrame]
    id: str
    kind: Literal["tiles"]
    label: str
    max_zoom: int
    opacity: float
    provider: str
    tile_size: int
    tile_template: str
    legend: None | RasterOverlayLegend | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.raster_overlay_legend import RasterOverlayLegend  # noqa: PLC0415

        attribution = self.attribution

        draw_order = self.draw_order

        frames = []
        for frames_item_data in self.frames:
            frames_item = frames_item_data.to_dict()
            frames.append(frames_item)

        id = self.id

        kind = self.kind

        label = self.label

        max_zoom = self.max_zoom

        opacity = self.opacity

        provider = self.provider

        tile_size = self.tile_size

        tile_template = self.tile_template

        legend: dict[str, Any] | None | Unset
        if isinstance(self.legend, Unset):
            legend = UNSET
        elif isinstance(self.legend, RasterOverlayLegend):
            legend = self.legend.to_dict()
        else:
            legend = self.legend

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "attribution": attribution,
                "draw_order": draw_order,
                "frames": frames,
                "id": id,
                "kind": kind,
                "label": label,
                "max_zoom": max_zoom,
                "opacity": opacity,
                "provider": provider,
                "tile_size": tile_size,
                "tile_template": tile_template,
            }
        )
        if legend is not UNSET:
            field_dict["legend"] = legend

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.geo_overlay_frame import GeoOverlayFrame  # noqa: PLC0415
        from ..models.raster_overlay_legend import RasterOverlayLegend  # noqa: PLC0415

        d = dict(src_dict)
        attribution = d.pop("attribution")

        draw_order = d.pop("draw_order")

        frames = []
        _frames = d.pop("frames")
        for frames_item_data in _frames:
            frames_item = GeoOverlayFrame.from_dict(frames_item_data)

            frames.append(frames_item)

        id = d.pop("id")

        kind = cast(Literal["tiles"], d.pop("kind"))
        if kind != "tiles":
            raise ValueError(f"kind must match const 'tiles', got '{kind}'")

        label = d.pop("label")

        max_zoom = d.pop("max_zoom")

        opacity = d.pop("opacity")

        provider = d.pop("provider")

        tile_size = d.pop("tile_size")

        tile_template = d.pop("tile_template")

        def _parse_legend(data: object) -> None | RasterOverlayLegend | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "stops",
                    "title",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "stops" not in data:
                    raise TypeError("Missing required response field")
                if "stops" in data:
                    field_value = data["stops"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "title" in data:
                    field_value = data["title"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")

                legend_type_0 = RasterOverlayLegend.from_dict(data)

                return legend_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RasterOverlayLegend | Unset, data)

        legend = _parse_legend(d.pop("legend", UNSET))

        geo_tile_overlay_read = cls(
            attribution=attribution,
            draw_order=draw_order,
            frames=frames,
            id=id,
            kind=kind,
            label=label,
            max_zoom=max_zoom,
            opacity=opacity,
            provider=provider,
            tile_size=tile_size,
            tile_template=tile_template,
            legend=legend,
        )

        return geo_tile_overlay_read
