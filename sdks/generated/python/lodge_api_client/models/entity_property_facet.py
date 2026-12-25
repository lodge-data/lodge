from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.facet_value_count import FacetValueCount


T = TypeVar("T", bound="EntityPropertyFacet")


@_attrs_define
class EntityPropertyFacet:
    """Filter statistics for one property; which keys appear depends on value_type.

    Attributes:
        key (str):
        value_type (str):
        count (int | None | Unset):
        max_ (float | None | str | Unset): number and date properties.
        min_ (float | None | str | Unset): number and date properties.
        pending (bool | None | Unset): true when the statistics are not computed yet.
        top_values (list[FacetValueCount] | None | Unset):
    """

    key: str
    value_type: str
    count: int | None | Unset = UNSET
    max_: float | None | str | Unset = UNSET
    min_: float | None | str | Unset = UNSET
    pending: bool | None | Unset = UNSET
    top_values: list[FacetValueCount] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        key = self.key

        value_type = self.value_type

        count: int | None | Unset
        if isinstance(self.count, Unset):
            count = UNSET
        else:
            count = self.count

        max_: float | None | str | Unset
        if isinstance(self.max_, Unset):
            max_ = UNSET
        else:
            max_ = self.max_

        min_: float | None | str | Unset
        if isinstance(self.min_, Unset):
            min_ = UNSET
        else:
            min_ = self.min_

        pending: bool | None | Unset
        if isinstance(self.pending, Unset):
            pending = UNSET
        else:
            pending = self.pending

        top_values: list[dict[str, Any]] | None | Unset
        if isinstance(self.top_values, Unset):
            top_values = UNSET
        elif isinstance(self.top_values, list):
            top_values = []
            for top_values_type_0_item_data in self.top_values:
                top_values_type_0_item = top_values_type_0_item_data.to_dict()
                top_values.append(top_values_type_0_item)

        else:
            top_values = self.top_values

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "key": key,
                "value_type": value_type,
            }
        )
        if count is not UNSET:
            field_dict["count"] = count
        if max_ is not UNSET:
            field_dict["max"] = max_
        if min_ is not UNSET:
            field_dict["min"] = min_
        if pending is not UNSET:
            field_dict["pending"] = pending
        if top_values is not UNSET:
            field_dict["top_values"] = top_values

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.facet_value_count import FacetValueCount  # noqa: PLC0415

        d = dict(src_dict)
        key = d.pop("key")

        value_type = d.pop("value_type")

        def _parse_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        count = _parse_count(d.pop("count", UNSET))

        def _parse_max_(data: object) -> float | None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | str | Unset, data)

        max_ = _parse_max_(d.pop("max", UNSET))

        def _parse_min_(data: object) -> float | None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | str | Unset, data)

        min_ = _parse_min_(d.pop("min", UNSET))

        def _parse_pending(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        pending = _parse_pending(d.pop("pending", UNSET))

        def _parse_top_values(data: object) -> list[FacetValueCount] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                top_values_type_0 = []
                _top_values_type_0 = data
                for top_values_type_0_item_data in _top_values_type_0:
                    top_values_type_0_item = FacetValueCount.from_dict(top_values_type_0_item_data)

                    top_values_type_0.append(top_values_type_0_item)

                return top_values_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[FacetValueCount] | None | Unset, data)

        top_values = _parse_top_values(d.pop("top_values", UNSET))

        entity_property_facet = cls(
            key=key,
            value_type=value_type,
            count=count,
            max_=max_,
            min_=min_,
            pending=pending,
            top_values=top_values,
        )

        entity_property_facet.additional_properties = d
        return entity_property_facet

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
