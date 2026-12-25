from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="TimeseriesSummaryStats")


@_attrs_define
class TimeseriesSummaryStats:
    """Aggregates for one property; value_fields narrows which keys appear.

    Attributes:
        count (int | None | Unset):
        first (Any | Unset):
        last (Any | Unset):
        max_ (Any | Unset):
        mean (float | None | Unset):
        min_ (Any | Unset):
        numeric_count (int | None | Unset):
        source_ref_ids (list[str] | None | Unset):
        sum_ (float | None | Unset):
    """

    count: int | None | Unset = UNSET
    first: Any | Unset = UNSET
    last: Any | Unset = UNSET
    max_: Any | Unset = UNSET
    mean: float | None | Unset = UNSET
    min_: Any | Unset = UNSET
    numeric_count: int | None | Unset = UNSET
    source_ref_ids: list[str] | None | Unset = UNSET
    sum_: float | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        count: int | None | Unset
        if isinstance(self.count, Unset):
            count = UNSET
        else:
            count = self.count

        first = self.first

        last = self.last

        max_ = self.max_

        mean: float | None | Unset
        if isinstance(self.mean, Unset):
            mean = UNSET
        else:
            mean = self.mean

        min_ = self.min_

        numeric_count: int | None | Unset
        if isinstance(self.numeric_count, Unset):
            numeric_count = UNSET
        else:
            numeric_count = self.numeric_count

        source_ref_ids: list[str] | None | Unset
        if isinstance(self.source_ref_ids, Unset):
            source_ref_ids = UNSET
        elif isinstance(self.source_ref_ids, list):
            source_ref_ids = self.source_ref_ids

        else:
            source_ref_ids = self.source_ref_ids

        sum_: float | None | Unset
        if isinstance(self.sum_, Unset):
            sum_ = UNSET
        else:
            sum_ = self.sum_

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if count is not UNSET:
            field_dict["count"] = count
        if first is not UNSET:
            field_dict["first"] = first
        if last is not UNSET:
            field_dict["last"] = last
        if max_ is not UNSET:
            field_dict["max"] = max_
        if mean is not UNSET:
            field_dict["mean"] = mean
        if min_ is not UNSET:
            field_dict["min"] = min_
        if numeric_count is not UNSET:
            field_dict["numeric_count"] = numeric_count
        if source_ref_ids is not UNSET:
            field_dict["source_ref_ids"] = source_ref_ids
        if sum_ is not UNSET:
            field_dict["sum"] = sum_

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        count = _parse_count(d.pop("count", UNSET))

        first = d.pop("first", UNSET)

        last = d.pop("last", UNSET)

        max_ = d.pop("max", UNSET)

        def _parse_mean(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        mean = _parse_mean(d.pop("mean", UNSET))

        min_ = d.pop("min", UNSET)

        def _parse_numeric_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        numeric_count = _parse_numeric_count(d.pop("numeric_count", UNSET))

        def _parse_source_ref_ids(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                source_ref_ids_type_0 = cast(list[str], data)

                return source_ref_ids_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        source_ref_ids = _parse_source_ref_ids(d.pop("source_ref_ids", UNSET))

        def _parse_sum_(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        sum_ = _parse_sum_(d.pop("sum", UNSET))

        timeseries_summary_stats = cls(
            count=count,
            first=first,
            last=last,
            max_=max_,
            mean=mean,
            min_=min_,
            numeric_count=numeric_count,
            source_ref_ids=source_ref_ids,
            sum_=sum_,
        )

        timeseries_summary_stats.additional_properties = d
        return timeseries_summary_stats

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
