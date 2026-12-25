from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityResolutionRunResume")


@_attrs_define
class EntityResolutionRunResume:
    """
    Attributes:
        embedding_reservoir_ceiling (int):
    """

    embedding_reservoir_ceiling: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        embedding_reservoir_ceiling = self.embedding_reservoir_ceiling

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "embedding_reservoir_ceiling": embedding_reservoir_ceiling,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        embedding_reservoir_ceiling = d.pop("embedding_reservoir_ceiling")

        entity_resolution_run_resume = cls(
            embedding_reservoir_ceiling=embedding_reservoir_ceiling,
        )

        entity_resolution_run_resume.additional_properties = d
        return entity_resolution_run_resume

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
