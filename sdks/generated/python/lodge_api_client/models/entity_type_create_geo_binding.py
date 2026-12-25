from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityTypeCreateGeoBinding")


@_attrs_define
class EntityTypeCreateGeoBinding:
    """Declares how entities of this type get a position on the map. ``{}`` means unbound. Otherwise ``kind`` is one of
    ['geojson', 'lat_lon', 'wkt']: ``lat_lon`` names ``lat_property`` and ``lon_property``; ``wkt`` and ``geojson`` name
    a ``geometry_property`` that must be declared with type 'geometry'. An optional ``srid`` must be 4326, because
    nothing is reprojected and assuming another reference would place entities hundreds of kilometres off. A ``lat_lon``
    binding may set ``temporal: true``: positions are then dated latitude/longitude observations (entity writes refuse
    flat coordinates and take dated values), and the type keeps a location history as a ``geo_track_binding`` over the
    same two properties would. A ``wkt`` or ``geojson`` binding may also style its shapes: ``height_property`` (a number
    property holding the shape's top above the ground) with ``height_unit`` 'm' or 'ft', and optionally
    ``base_height_property`` (a number property holding its bottom, same unit), raises polygons as 3D massing on the
    terrain; ``color_property`` with ``color_scale`` 'categorical' (string, enum, boolean or number property) or
    'numeric' (number property) colours them by that value. A shape with no positive height above its base draws flat.
    Changing ``kind`` or a placement property re-places this type's entities in the same transaction; changing only the
    style re-places nothing.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_type_create_geo_binding = cls()

        entity_type_create_geo_binding.additional_properties = d
        return entity_type_create_geo_binding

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
