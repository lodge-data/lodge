from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.raster_overlay_legend_stop import RasterOverlayLegendStop


T = TypeVar("T", bound="RasterOverlayLegend")


@_attrs_define
class RasterOverlayLegend:
    """
    Attributes:
        stops (list[RasterOverlayLegendStop]):
        title (None | str | Unset):
    """

    stops: list[RasterOverlayLegendStop]
    title: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        stops = []
        for stops_item_data in self.stops:
            stops_item = stops_item_data.to_dict()
            stops.append(stops_item)

        title: None | str | Unset
        if isinstance(self.title, Unset):
            title = UNSET
        else:
            title = self.title

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "stops": stops,
            }
        )
        if title is not UNSET:
            field_dict["title"] = title

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.raster_overlay_legend_stop import RasterOverlayLegendStop  # noqa: PLC0415

        d = dict(src_dict)
        stops = []
        _stops = d.pop("stops")
        for stops_item_data in _stops:
            stops_item = RasterOverlayLegendStop.from_dict(stops_item_data)

            stops.append(stops_item)

        def _parse_title(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        title = _parse_title(d.pop("title", UNSET))

        raster_overlay_legend = cls(
            stops=stops,
            title=title,
        )

        return raster_overlay_legend
