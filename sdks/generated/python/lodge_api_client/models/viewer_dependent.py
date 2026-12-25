from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="ViewerDependent")


@_attrs_define
class ViewerDependent:
    """
    Attributes:
        consent_given (bool):
        guest_id (str):
        name (str):
        relationship (str):
    """

    consent_given: bool
    guest_id: str
    name: str
    relationship: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        consent_given = self.consent_given

        guest_id = self.guest_id

        name = self.name

        relationship = self.relationship

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "consent_given": consent_given,
                "guest_id": guest_id,
                "name": name,
                "relationship": relationship,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        consent_given = d.pop("consent_given")

        guest_id = d.pop("guest_id")

        name = d.pop("name")

        relationship = d.pop("relationship")

        viewer_dependent = cls(
            consent_given=consent_given,
            guest_id=guest_id,
            name=name,
            relationship=relationship,
        )

        viewer_dependent.additional_properties = d
        return viewer_dependent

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
