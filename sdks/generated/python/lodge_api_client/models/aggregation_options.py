from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.aggregation_option import AggregationOption


T = TypeVar("T", bound="AggregationOptions")


@_attrs_define
class AggregationOptions:
    """
    Attributes:
        options (list[AggregationOption]):
        recommended (str):
        recommended_reason (str):
        row_count (int):
        connector_display_name (None | str | Unset):
        distinct_identity_count (int | None | Unset):
    """

    options: list[AggregationOption]
    recommended: str
    recommended_reason: str
    row_count: int
    connector_display_name: None | str | Unset = UNSET
    distinct_identity_count: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        options = []
        for options_item_data in self.options:
            options_item = options_item_data.to_dict()
            options.append(options_item)

        recommended = self.recommended

        recommended_reason = self.recommended_reason

        row_count = self.row_count

        connector_display_name: None | str | Unset
        if isinstance(self.connector_display_name, Unset):
            connector_display_name = UNSET
        else:
            connector_display_name = self.connector_display_name

        distinct_identity_count: int | None | Unset
        if isinstance(self.distinct_identity_count, Unset):
            distinct_identity_count = UNSET
        else:
            distinct_identity_count = self.distinct_identity_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "options": options,
                "recommended": recommended,
                "recommended_reason": recommended_reason,
                "row_count": row_count,
            }
        )
        if connector_display_name is not UNSET:
            field_dict["connector_display_name"] = connector_display_name
        if distinct_identity_count is not UNSET:
            field_dict["distinct_identity_count"] = distinct_identity_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.aggregation_option import AggregationOption  # noqa: PLC0415

        d = dict(src_dict)
        options = []
        _options = d.pop("options")
        for options_item_data in _options:
            options_item = AggregationOption.from_dict(options_item_data)

            options.append(options_item)

        recommended = d.pop("recommended")

        recommended_reason = d.pop("recommended_reason")

        row_count = d.pop("row_count")

        def _parse_connector_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        connector_display_name = _parse_connector_display_name(d.pop("connector_display_name", UNSET))

        def _parse_distinct_identity_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        distinct_identity_count = _parse_distinct_identity_count(d.pop("distinct_identity_count", UNSET))

        aggregation_options = cls(
            options=options,
            recommended=recommended,
            recommended_reason=recommended_reason,
            row_count=row_count,
            connector_display_name=connector_display_name,
            distinct_identity_count=distinct_identity_count,
        )

        aggregation_options.additional_properties = d
        return aggregation_options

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
