from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.raster_overlay_legend import RasterOverlayLegend


T = TypeVar("T", bound="GeoRasterOverlayFromFile")


@_attrs_define
class GeoRasterOverlayFromFile:
    """Publish an overlay from a file the project already holds.

    Attributes:
        bounds (list[float]):
        file_id (UUID):
        label (str):
        draw_order (int | Unset):  Default: 0.
        entity_id (None | Unset | UUID):
        legend (None | RasterOverlayLegend | Unset):
        opacity (float | Unset):  Default: 0.8.
    """

    bounds: list[float]
    file_id: UUID
    label: str
    draw_order: int | Unset = 0
    entity_id: None | Unset | UUID = UNSET
    legend: None | RasterOverlayLegend | Unset = UNSET
    opacity: float | Unset = 0.8

    def to_dict(self) -> dict[str, Any]:
        from ..models.raster_overlay_legend import RasterOverlayLegend  # noqa: PLC0415

        bounds = []
        for bounds_item_data in self.bounds:
            bounds_item: float
            bounds_item = bounds_item_data
            bounds.append(bounds_item)

        file_id = str(self.file_id)

        label = self.label

        draw_order = self.draw_order

        entity_id: None | str | Unset
        if isinstance(self.entity_id, Unset):
            entity_id = UNSET
        elif isinstance(self.entity_id, UUID):
            entity_id = str(self.entity_id)
        else:
            entity_id = self.entity_id

        legend: dict[str, Any] | None | Unset
        if isinstance(self.legend, Unset):
            legend = UNSET
        elif isinstance(self.legend, RasterOverlayLegend):
            legend = self.legend.to_dict()
        else:
            legend = self.legend

        opacity = self.opacity

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "bounds": bounds,
                "file_id": file_id,
                "label": label,
            }
        )
        if draw_order is not UNSET:
            field_dict["draw_order"] = draw_order
        if entity_id is not UNSET:
            field_dict["entity_id"] = entity_id
        if legend is not UNSET:
            field_dict["legend"] = legend
        if opacity is not UNSET:
            field_dict["opacity"] = opacity

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.raster_overlay_legend import RasterOverlayLegend  # noqa: PLC0415

        d = dict(src_dict)
        bounds = []
        _bounds = d.pop("bounds")
        for bounds_item_data in _bounds:

            def _parse_bounds_item(data: object) -> float:
                return cast(float, data)

            bounds_item = _parse_bounds_item(bounds_item_data)

            bounds.append(bounds_item)

        file_id = UUID(d.pop("file_id"))

        label = d.pop("label")

        draw_order = d.pop("draw_order", UNSET)

        def _parse_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                entity_id_type_0 = UUID(data)

                return entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        entity_id = _parse_entity_id(d.pop("entity_id", UNSET))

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

        opacity = d.pop("opacity", UNSET)

        geo_raster_overlay_from_file = cls(
            bounds=bounds,
            file_id=file_id,
            label=label,
            draw_order=draw_order,
            entity_id=entity_id,
            legend=legend,
            opacity=opacity,
        )

        return geo_raster_overlay_from_file
