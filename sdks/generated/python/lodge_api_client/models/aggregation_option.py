from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AggregationOption")


@_attrs_define
class AggregationOption:
    """One row of the aggregation choice card.

    ``predicted_entity_count`` is the number of Entity rows the
    materializer would create. ``required_fields`` lists the additional
    ``mapping_config`` keys the operator must fill in for this mode to
    validate (e.g. ``latest_recency_column`` for latest_per_identity).

        Attributes:
            aggregation (str):
            description (str):
            label (str):
            predicted_entity_count (int):
            required_fields (list[str]):
    """

    aggregation: str
    description: str
    label: str
    predicted_entity_count: int
    required_fields: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        aggregation = self.aggregation

        description = self.description

        label = self.label

        predicted_entity_count = self.predicted_entity_count

        required_fields = self.required_fields

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "aggregation": aggregation,
                "description": description,
                "label": label,
                "predicted_entity_count": predicted_entity_count,
                "required_fields": required_fields,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        aggregation = d.pop("aggregation")

        description = d.pop("description")

        label = d.pop("label")

        predicted_entity_count = d.pop("predicted_entity_count")

        required_fields = cast(list[str], d.pop("required_fields"))

        aggregation_option = cls(
            aggregation=aggregation,
            description=description,
            label=label,
            predicted_entity_count=predicted_entity_count,
            required_fields=required_fields,
        )

        aggregation_option.additional_properties = d
        return aggregation_option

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
