from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.timeseries_summary_group import TimeseriesSummaryGroup
    from ..models.timeseries_summary_values_type_0 import TimeseriesSummaryValuesType0


T = TypeVar("T", bound="TimeseriesSummary")


@_attrs_define
class TimeseriesSummary:
    """
    Attributes:
        group (TimeseriesSummaryGroup):
        observation_count (int):
        timestamps (list[str]):
        values (None | TimeseriesSummaryValuesType0 | Unset): Keyed by property name.
        window (None | str | Unset): Present for named windows only.
    """

    group: TimeseriesSummaryGroup
    observation_count: int
    timestamps: list[str]
    values: None | TimeseriesSummaryValuesType0 | Unset = UNSET
    window: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.timeseries_summary_values_type_0 import TimeseriesSummaryValuesType0  # noqa: PLC0415

        group = self.group.to_dict()

        observation_count = self.observation_count

        timestamps = self.timestamps

        values: dict[str, Any] | None | Unset
        if isinstance(self.values, Unset):
            values = UNSET
        elif isinstance(self.values, TimeseriesSummaryValuesType0):
            values = self.values.to_dict()
        else:
            values = self.values

        window: None | str | Unset
        if isinstance(self.window, Unset):
            window = UNSET
        else:
            window = self.window

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "group": group,
                "observation_count": observation_count,
                "timestamps": timestamps,
            }
        )
        if values is not UNSET:
            field_dict["values"] = values
        if window is not UNSET:
            field_dict["window"] = window

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.timeseries_summary_group import TimeseriesSummaryGroup  # noqa: PLC0415
        from ..models.timeseries_summary_values_type_0 import TimeseriesSummaryValuesType0  # noqa: PLC0415

        d = dict(src_dict)
        group = TimeseriesSummaryGroup.from_dict(d.pop("group"))

        observation_count = d.pop("observation_count")

        timestamps = cast(list[str], d.pop("timestamps"))

        def _parse_values(data: object) -> None | TimeseriesSummaryValuesType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                values_type_0 = TimeseriesSummaryValuesType0.from_dict(data)

                return values_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSummaryValuesType0 | Unset, data)

        values = _parse_values(d.pop("values", UNSET))

        def _parse_window(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        window = _parse_window(d.pop("window", UNSET))

        timeseries_summary = cls(
            group=group,
            observation_count=observation_count,
            timestamps=timestamps,
            values=values,
            window=window,
        )

        timeseries_summary.additional_properties = d
        return timeseries_summary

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
