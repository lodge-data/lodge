from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.timeseries_observation_write import TimeseriesObservationWrite


T = TypeVar("T", bound="TimeseriesObservationsInserted")


@_attrs_define
class TimeseriesObservationsInserted:
    """
    Attributes:
        entity_id (UUID): On a checked-out branch this is the branch working copy's id.
        inserted (int):
        observations (list[TimeseriesObservationWrite]):
        property_name (str):
        replayed (int):
    """

    entity_id: UUID
    inserted: int
    observations: list[TimeseriesObservationWrite]
    property_name: str
    replayed: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_id = str(self.entity_id)

        inserted = self.inserted

        observations = []
        for observations_item_data in self.observations:
            observations_item = observations_item_data.to_dict()
            observations.append(observations_item)

        property_name = self.property_name

        replayed = self.replayed

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
                "inserted": inserted,
                "observations": observations,
                "property_name": property_name,
                "replayed": replayed,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.timeseries_observation_write import TimeseriesObservationWrite  # noqa: PLC0415

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        inserted = d.pop("inserted")

        observations = []
        _observations = d.pop("observations")
        for observations_item_data in _observations:
            observations_item = TimeseriesObservationWrite.from_dict(observations_item_data)

            observations.append(observations_item)

        property_name = d.pop("property_name")

        replayed = d.pop("replayed")

        timeseries_observations_inserted = cls(
            entity_id=entity_id,
            inserted=inserted,
            observations=observations,
            property_name=property_name,
            replayed=replayed,
        )

        timeseries_observations_inserted.additional_properties = d
        return timeseries_observations_inserted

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
