from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.stored_observation import StoredObservation


T = TypeVar("T", bound="EntityWriteStorage")


@_attrs_define
class EntityWriteStorage:
    """Where each property in the request was stored.

    Attributes:
        properties (list[str]): Property names written as flat values.
        timeseries_observations (list[StoredObservation]): Dated values of temporal properties, written as time-series
            observations.
    """

    properties: list[str]
    timeseries_observations: list[StoredObservation]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        properties = self.properties

        timeseries_observations = []
        for timeseries_observations_item_data in self.timeseries_observations:
            timeseries_observations_item = timeseries_observations_item_data.to_dict()
            timeseries_observations.append(timeseries_observations_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "properties": properties,
                "timeseries_observations": timeseries_observations,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.stored_observation import StoredObservation  # noqa: PLC0415

        d = dict(src_dict)
        properties = cast(list[str], d.pop("properties"))

        timeseries_observations = []
        _timeseries_observations = d.pop("timeseries_observations")
        for timeseries_observations_item_data in _timeseries_observations:
            timeseries_observations_item = StoredObservation.from_dict(timeseries_observations_item_data)

            timeseries_observations.append(timeseries_observations_item)

        entity_write_storage = cls(
            properties=properties,
            timeseries_observations=timeseries_observations,
        )

        entity_write_storage.additional_properties = d
        return entity_write_storage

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
