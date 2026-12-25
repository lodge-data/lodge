from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="TimeseriesSummaryFormat")


@_attrs_define
class TimeseriesSummaryFormat:
    """Decodes compact summaries: each summary is a positional array.

    Versions 1 and 2 (``compact``) give each summary a stats array per property.
    Version 3 (``columnar``) stores each summary as ``[window_index | null,
    group_index, observation_count, timestamp_indexes, cells]``: ``group_index``
    points into ``groups``, and a cell is ``null`` (absent), a bare number (one
    numeric observation: count and numeric_count are 1, source_ref_ids is empty,
    and every other requested field equals the number), a bare string or boolean
    (one non-numeric observation: count 1, numeric_count 0, sum/mean/min/max
    null, first and last the value, source_ref_ids empty), or the stats array.

        Attributes:
            group_by (list[str]):
            property_names (list[str]):
            timestamps (list[str]):
            value_fields (list[str]):
            version (int):
            groups (list[list[Any]] | None | Unset): Version 3: distinct group value lists, in group_by order.
            windows (list[str] | None | Unset):
    """

    group_by: list[str]
    property_names: list[str]
    timestamps: list[str]
    value_fields: list[str]
    version: int
    groups: list[list[Any]] | None | Unset = UNSET
    windows: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        group_by = self.group_by

        property_names = self.property_names

        timestamps = self.timestamps

        value_fields = self.value_fields

        version = self.version

        groups: list[list[Any]] | None | Unset
        if isinstance(self.groups, Unset):
            groups = UNSET
        elif isinstance(self.groups, list):
            groups = []
            for groups_type_0_item_data in self.groups:
                groups_type_0_item = groups_type_0_item_data

                groups.append(groups_type_0_item)

        else:
            groups = self.groups

        windows: list[str] | None | Unset
        if isinstance(self.windows, Unset):
            windows = UNSET
        elif isinstance(self.windows, list):
            windows = self.windows

        else:
            windows = self.windows

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "group_by": group_by,
                "property_names": property_names,
                "timestamps": timestamps,
                "value_fields": value_fields,
                "version": version,
            }
        )
        if groups is not UNSET:
            field_dict["groups"] = groups
        if windows is not UNSET:
            field_dict["windows"] = windows

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        group_by = cast(list[str], d.pop("group_by"))

        property_names = cast(list[str], d.pop("property_names"))

        timestamps = cast(list[str], d.pop("timestamps"))

        value_fields = cast(list[str], d.pop("value_fields"))

        version = d.pop("version")

        def _parse_groups(data: object) -> list[list[Any]] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                groups_type_0 = []
                _groups_type_0 = data
                for groups_type_0_item_data in _groups_type_0:
                    groups_type_0_item = cast(list[Any], groups_type_0_item_data)

                    groups_type_0.append(groups_type_0_item)

                return groups_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[list[Any]] | None | Unset, data)

        groups = _parse_groups(d.pop("groups", UNSET))

        def _parse_windows(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                windows_type_0 = cast(list[str], data)

                return windows_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        windows = _parse_windows(d.pop("windows", UNSET))

        timeseries_summary_format = cls(
            group_by=group_by,
            property_names=property_names,
            timestamps=timestamps,
            value_fields=value_fields,
            version=version,
            groups=groups,
            windows=windows,
        )

        timeseries_summary_format.additional_properties = d
        return timeseries_summary_format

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
