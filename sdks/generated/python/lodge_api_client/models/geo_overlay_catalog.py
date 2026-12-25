from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.geo_image_overlay_read import GeoImageOverlayRead
    from ..models.geo_tile_overlay_read import GeoTileOverlayRead


T = TypeVar("T", bound="GeoOverlayCatalog")


@_attrs_define
class GeoOverlayCatalog:
    """
    Attributes:
        overlays (list[GeoImageOverlayRead | GeoTileOverlayRead]):
    """

    overlays: list[GeoImageOverlayRead | GeoTileOverlayRead]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.geo_tile_overlay_read import GeoTileOverlayRead  # noqa: PLC0415

        overlays = []
        for overlays_item_data in self.overlays:
            overlays_item: dict[str, Any]
            if isinstance(overlays_item_data, GeoTileOverlayRead):
                overlays_item = overlays_item_data.to_dict()
            else:
                overlays_item = overlays_item_data.to_dict()

            overlays.append(overlays_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "overlays": overlays,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.geo_image_overlay_read import GeoImageOverlayRead  # noqa: PLC0415
        from ..models.geo_tile_overlay_read import GeoTileOverlayRead  # noqa: PLC0415

        d = dict(src_dict)
        overlays = []
        _overlays = d.pop("overlays")
        for overlays_item_data in _overlays:

            def _parse_overlays_item(data: object) -> GeoImageOverlayRead | GeoTileOverlayRead:
                try:
                    if not isinstance(data, dict):
                        raise TypeError()
                    if not isinstance(data, dict) or set(data) - {
                        "attribution",
                        "draw_order",
                        "frames",
                        "id",
                        "kind",
                        "label",
                        "legend",
                        "max_zoom",
                        "opacity",
                        "provider",
                        "tile_size",
                        "tile_template",
                    }:
                        raise TypeError("Unexpected fields in closed response")
                    if "attribution" not in data:
                        raise TypeError("Missing required response field")
                    if "attribution" in data:
                        field_value = data["attribution"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "draw_order" not in data:
                        raise TypeError("Missing required response field")
                    if "draw_order" in data:
                        field_value = data["draw_order"]
                        if type(field_value) not in [int]:
                            raise TypeError("Invalid response field type")
                    if "frames" not in data:
                        raise TypeError("Missing required response field")
                    if "frames" in data:
                        field_value = data["frames"]
                        if type(field_value) not in [list]:
                            raise TypeError("Invalid response field type")
                    if "id" not in data:
                        raise TypeError("Missing required response field")
                    if "id" in data:
                        field_value = data["id"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "kind" not in data:
                        raise TypeError("Missing required response field")
                    if "kind" in data:
                        field_value = data["kind"]
                        if type(field_value) is not str or field_value != "tiles":
                            raise ValueError("Response field does not match its literal")
                    if "label" not in data:
                        raise TypeError("Missing required response field")
                    if "label" in data:
                        field_value = data["label"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "legend" in data:
                        field_value = data["legend"]
                        pass
                    if "max_zoom" not in data:
                        raise TypeError("Missing required response field")
                    if "max_zoom" in data:
                        field_value = data["max_zoom"]
                        if type(field_value) not in [int]:
                            raise TypeError("Invalid response field type")
                    if "opacity" not in data:
                        raise TypeError("Missing required response field")
                    if "opacity" in data:
                        field_value = data["opacity"]
                        if type(field_value) not in [int, float]:
                            raise TypeError("Invalid response field type")
                    if "provider" not in data:
                        raise TypeError("Missing required response field")
                    if "provider" in data:
                        field_value = data["provider"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")
                    if "tile_size" not in data:
                        raise TypeError("Missing required response field")
                    if "tile_size" in data:
                        field_value = data["tile_size"]
                        if type(field_value) not in [int]:
                            raise TypeError("Invalid response field type")
                    if "tile_template" not in data:
                        raise TypeError("Missing required response field")
                    if "tile_template" in data:
                        field_value = data["tile_template"]
                        if type(field_value) not in [str]:
                            raise TypeError("Invalid response field type")

                    overlays_item_type_0 = GeoTileOverlayRead.from_dict(data)

                    return overlays_item_type_0
                except (TypeError, ValueError, AttributeError, KeyError):
                    pass
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "attribution",
                    "bounds",
                    "draw_order",
                    "entity_id",
                    "id",
                    "image_url",
                    "kind",
                    "label",
                    "legend",
                    "opacity",
                    "provider",
                    "updated_at",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "attribution" not in data:
                    raise TypeError("Missing required response field")
                if "attribution" in data:
                    field_value = data["attribution"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "bounds" not in data:
                    raise TypeError("Missing required response field")
                if "bounds" in data:
                    field_value = data["bounds"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "draw_order" not in data:
                    raise TypeError("Missing required response field")
                if "draw_order" in data:
                    field_value = data["draw_order"]
                    if type(field_value) not in [int]:
                        raise TypeError("Invalid response field type")
                if "entity_id" in data:
                    field_value = data["entity_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "id" not in data:
                    raise TypeError("Missing required response field")
                if "id" in data:
                    field_value = data["id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "image_url" not in data:
                    raise TypeError("Missing required response field")
                if "image_url" in data:
                    field_value = data["image_url"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "kind" not in data:
                    raise TypeError("Missing required response field")
                if "kind" in data:
                    field_value = data["kind"]
                    if type(field_value) is not str or field_value != "image":
                        raise ValueError("Response field does not match its literal")
                if "label" not in data:
                    raise TypeError("Missing required response field")
                if "label" in data:
                    field_value = data["label"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "legend" in data:
                    field_value = data["legend"]
                    pass
                if "opacity" not in data:
                    raise TypeError("Missing required response field")
                if "opacity" in data:
                    field_value = data["opacity"]
                    if type(field_value) not in [int, float]:
                        raise TypeError("Invalid response field type")
                if "provider" not in data:
                    raise TypeError("Missing required response field")
                if "provider" in data:
                    field_value = data["provider"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "updated_at" not in data:
                    raise TypeError("Missing required response field")
                if "updated_at" in data:
                    field_value = data["updated_at"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")

                overlays_item_type_1 = GeoImageOverlayRead.from_dict(data)

                return overlays_item_type_1

            overlays_item = _parse_overlays_item(overlays_item_data)

            overlays.append(overlays_item)

        geo_overlay_catalog = cls(
            overlays=overlays,
        )

        geo_overlay_catalog.additional_properties = d
        return geo_overlay_catalog

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
