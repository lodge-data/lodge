from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="StoredObservation")


@_attrs_define
class StoredObservation:
    """One dated value written as an entity time-series observation.

    Attributes:
        created (bool): false when the same dated value was already recorded and was not duplicated.
        observation_id (UUID):
        observed_at (str):
        property_name (str):
        valid_from (None | str):
        valid_to (None | str):
        value (Any):
    """

    created: bool
    observation_id: UUID
    observed_at: str
    property_name: str
    valid_from: None | str
    valid_to: None | str
    value: Any
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created = self.created

        observation_id = str(self.observation_id)

        observed_at = self.observed_at

        property_name = self.property_name

        valid_from: None | str
        valid_from = self.valid_from

        valid_to: None | str
        valid_to = self.valid_to

        value = self.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created": created,
                "observation_id": observation_id,
                "observed_at": observed_at,
                "property_name": property_name,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "value": value,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        created = d.pop("created")

        observation_id = UUID(d.pop("observation_id"))

        observed_at = d.pop("observed_at")

        property_name = d.pop("property_name")

        def _parse_valid_from(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        valid_from = _parse_valid_from(d.pop("valid_from"))

        def _parse_valid_to(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        valid_to = _parse_valid_to(d.pop("valid_to"))

        value = d.pop("value")

        stored_observation = cls(
            created=created,
            observation_id=observation_id,
            observed_at=observed_at,
            property_name=property_name,
            valid_from=valid_from,
            valid_to=valid_to,
            value=value,
        )

        stored_observation.additional_properties = d
        return stored_observation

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
