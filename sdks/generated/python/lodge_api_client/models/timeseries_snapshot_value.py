from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="TimeseriesSnapshotValue")


@_attrs_define
class TimeseriesSnapshotValue:
    """Latest value of one time-series property at the snapshot instant.

    Attributes:
        first_observed_at (datetime.datetime | None):
        has_open_ended_interval (bool):
        last_observed_at (datetime.datetime | None):
        observed_at (datetime.datetime | None):
        property_name (str):
        source_count (int):
        value (Any): The observed value.
        value_type (str):
    """

    first_observed_at: datetime.datetime | None
    has_open_ended_interval: bool
    last_observed_at: datetime.datetime | None
    observed_at: datetime.datetime | None
    property_name: str
    source_count: int
    value: Any
    value_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        first_observed_at: None | str
        if isinstance(self.first_observed_at, datetime.datetime):
            first_observed_at = self.first_observed_at.isoformat()
        else:
            first_observed_at = self.first_observed_at

        has_open_ended_interval = self.has_open_ended_interval

        last_observed_at: None | str
        if isinstance(self.last_observed_at, datetime.datetime):
            last_observed_at = self.last_observed_at.isoformat()
        else:
            last_observed_at = self.last_observed_at

        observed_at: None | str
        if isinstance(self.observed_at, datetime.datetime):
            observed_at = self.observed_at.isoformat()
        else:
            observed_at = self.observed_at

        property_name = self.property_name

        source_count = self.source_count

        value = self.value

        value_type = self.value_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "first_observed_at": first_observed_at,
                "has_open_ended_interval": has_open_ended_interval,
                "last_observed_at": last_observed_at,
                "observed_at": observed_at,
                "property_name": property_name,
                "source_count": source_count,
                "value": value,
                "value_type": value_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_first_observed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                first_observed_at_type_0 = datetime.datetime.fromisoformat(data)

                return first_observed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        first_observed_at = _parse_first_observed_at(d.pop("first_observed_at"))

        has_open_ended_interval = d.pop("has_open_ended_interval")

        def _parse_last_observed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_observed_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_observed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_observed_at = _parse_last_observed_at(d.pop("last_observed_at"))

        def _parse_observed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                observed_at_type_0 = datetime.datetime.fromisoformat(data)

                return observed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        observed_at = _parse_observed_at(d.pop("observed_at"))

        property_name = d.pop("property_name")

        source_count = d.pop("source_count")

        value = d.pop("value")

        value_type = d.pop("value_type")

        timeseries_snapshot_value = cls(
            first_observed_at=first_observed_at,
            has_open_ended_interval=has_open_ended_interval,
            last_observed_at=last_observed_at,
            observed_at=observed_at,
            property_name=property_name,
            source_count=source_count,
            value=value,
            value_type=value_type,
        )

        timeseries_snapshot_value.additional_properties = d
        return timeseries_snapshot_value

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
