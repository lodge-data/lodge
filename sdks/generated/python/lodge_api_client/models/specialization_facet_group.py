from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.specialization_facet import SpecializationFacet


T = TypeVar("T", bound="SpecializationFacetGroup")


@_attrs_define
class SpecializationFacetGroup:
    """
    Attributes:
        count (int):
        facets (list[SpecializationFacet]):
        key (str):
        label (str):
    """

    count: int
    facets: list[SpecializationFacet]
    key: str
    label: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        count = self.count

        facets = []
        for facets_item_data in self.facets:
            facets_item = facets_item_data.to_dict()
            facets.append(facets_item)

        key = self.key

        label = self.label

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "count": count,
                "facets": facets,
                "key": key,
                "label": label,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.specialization_facet import SpecializationFacet  # noqa: PLC0415

        d = dict(src_dict)
        count = d.pop("count")

        facets = []
        _facets = d.pop("facets")
        for facets_item_data in _facets:
            facets_item = SpecializationFacet.from_dict(facets_item_data)

            facets.append(facets_item)

        key = d.pop("key")

        label = d.pop("label")

        specialization_facet_group = cls(
            count=count,
            facets=facets,
            key=key,
            label=label,
        )

        specialization_facet_group.additional_properties = d
        return specialization_facet_group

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
