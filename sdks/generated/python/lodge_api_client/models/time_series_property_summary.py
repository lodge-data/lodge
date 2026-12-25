from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="TimeSeriesPropertySummary")


@_attrs_define
class TimeSeriesPropertySummary:
    """
    Attributes:
        datatable_id (None | UUID):
        property_name (str):
        source_count (int): How many source refs back this property. >1 means the entity was merged and its timeline
            spans several source records.
        source_kind (str):
        timestamp_column (None | str):
        value_column (None | str):
        value_type (str):
    """

    datatable_id: None | UUID
    property_name: str
    source_count: int
    source_kind: str
    timestamp_column: None | str
    value_column: None | str
    value_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        datatable_id: None | str
        if isinstance(self.datatable_id, UUID):
            datatable_id = str(self.datatable_id)
        else:
            datatable_id = self.datatable_id

        property_name = self.property_name

        source_count = self.source_count

        source_kind = self.source_kind

        timestamp_column: None | str
        timestamp_column = self.timestamp_column

        value_column: None | str
        value_column = self.value_column

        value_type = self.value_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "datatable_id": datatable_id,
                "property_name": property_name,
                "source_count": source_count,
                "source_kind": source_kind,
                "timestamp_column": timestamp_column,
                "value_column": value_column,
                "value_type": value_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_datatable_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                datatable_id_type_0 = UUID(data)

                return datatable_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        datatable_id = _parse_datatable_id(d.pop("datatable_id"))

        property_name = d.pop("property_name")

        source_count = d.pop("source_count")

        source_kind = d.pop("source_kind")

        def _parse_timestamp_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        timestamp_column = _parse_timestamp_column(d.pop("timestamp_column"))

        def _parse_value_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        value_column = _parse_value_column(d.pop("value_column"))

        value_type = d.pop("value_type")

        time_series_property_summary = cls(
            datatable_id=datatable_id,
            property_name=property_name,
            source_count=source_count,
            source_kind=source_kind,
            timestamp_column=timestamp_column,
            value_column=value_column,
            value_type=value_type,
        )

        time_series_property_summary.additional_properties = d
        return time_series_property_summary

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
