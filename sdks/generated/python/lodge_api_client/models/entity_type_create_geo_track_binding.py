from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityTypeCreateGeoTrackBinding")


@_attrs_define
class EntityTypeCreateGeoTrackBinding:
    """Declares how entities of this type move. ``{}`` means the type does not move. Otherwise ``kind`` is 'lat_lon_series'
    naming ``lat_property`` and ``lon_property``, which must be time-series properties whose backing DataTable holds the
    observations. The OPTIONAL ``path_property`` names a property declared with type 'geometry' whose cells hold the
    road polyline the SOURCE supplied for that leg; when present the map draws that real geometry and labels it
    'supplied', and when absent it connects the observations and labels the result 'observed'. Nothing is ever
    interpolated into road shape by Lodge. An optional ``srid`` must be 4326. Changing this binding re-places nothing:
    motion is read from the source table at query time.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_type_create_geo_track_binding = cls()

        entity_type_create_geo_track_binding.additional_properties = d
        return entity_type_create_geo_track_binding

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
