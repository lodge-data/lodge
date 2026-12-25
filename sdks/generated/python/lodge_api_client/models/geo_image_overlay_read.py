from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.raster_overlay_legend import RasterOverlayLegend


T = TypeVar("T", bound="GeoImageOverlayRead")


@_attrs_define
class GeoImageOverlayRead:
    """One project image laid over ``bounds``, shown whenever it is on.

    Attributes:
        attribution (str):
        bounds (list[float]):
        draw_order (int):
        id (str):
        image_url (str):
        kind (Literal['image']):
        label (str):
        opacity (float):
        provider (str):
        updated_at (datetime.datetime):
        entity_id (None | Unset | UUID):
        legend (None | RasterOverlayLegend | Unset):
    """

    attribution: str
    bounds: list[float]
    draw_order: int
    id: str
    image_url: str
    kind: Literal["image"]
    label: str
    opacity: float
    provider: str
    updated_at: datetime.datetime
    entity_id: None | Unset | UUID = UNSET
    legend: None | RasterOverlayLegend | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.raster_overlay_legend import RasterOverlayLegend  # noqa: PLC0415

        attribution = self.attribution

        bounds = []
        for bounds_item_data in self.bounds:
            bounds_item: float
            bounds_item = bounds_item_data
            bounds.append(bounds_item)

        draw_order = self.draw_order

        id = self.id

        image_url = self.image_url

        kind = self.kind

        label = self.label

        opacity = self.opacity

        provider = self.provider

        updated_at = self.updated_at.isoformat()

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

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "attribution": attribution,
                "bounds": bounds,
                "draw_order": draw_order,
                "id": id,
                "image_url": image_url,
                "kind": kind,
                "label": label,
                "opacity": opacity,
                "provider": provider,
                "updated_at": updated_at,
            }
        )
        if entity_id is not UNSET:
            field_dict["entity_id"] = entity_id
        if legend is not UNSET:
            field_dict["legend"] = legend

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.raster_overlay_legend import RasterOverlayLegend  # noqa: PLC0415

        d = dict(src_dict)
        attribution = d.pop("attribution")

        bounds = []
        _bounds = d.pop("bounds")
        for bounds_item_data in _bounds:

            def _parse_bounds_item(data: object) -> float:
                return cast(float, data)

            bounds_item = _parse_bounds_item(bounds_item_data)

            bounds.append(bounds_item)

        draw_order = d.pop("draw_order")

        id = d.pop("id")

        image_url = d.pop("image_url")

        kind = cast(Literal["image"], d.pop("kind"))
        if kind != "image":
            raise ValueError(f"kind must match const 'image', got '{kind}'")

        label = d.pop("label")

        opacity = d.pop("opacity")

        provider = d.pop("provider")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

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

        geo_image_overlay_read = cls(
            attribution=attribution,
            bounds=bounds,
            draw_order=draw_order,
            id=id,
            image_url=image_url,
            kind=kind,
            label=label,
            opacity=opacity,
            provider=provider,
            updated_at=updated_at,
            entity_id=entity_id,
            legend=legend,
        )

        return geo_image_overlay_read
