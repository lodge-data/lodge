from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.history_summary_request_timestamp_mode import HistorySummaryRequestTimestampMode
from ..models.history_summary_request_value_fields_type_0_item import HistorySummaryRequestValueFieldsType0Item
from ..models.history_summary_request_wire_format import HistorySummaryRequestWireFormat
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.history_summary_projection import HistorySummaryProjection
    from ..models.history_summary_window import HistorySummaryWindow


T = TypeVar("T", bound="HistorySummaryRequest")


@_attrs_define
class HistorySummaryRequest:
    """
    Attributes:
        anchor_property (str):
        end (datetime.datetime):
        start (datetime.datetime):
        group_by (list[str] | Unset):
        include_source_refs (bool | Unset):  Default: True.
        projection (HistorySummaryProjection | None | Unset):
        timestamp_mode (HistorySummaryRequestTimestampMode | Unset):  Default: HistorySummaryRequestTimestampMode.ALL.
        value_fields (list[HistorySummaryRequestValueFieldsType0Item] | None | Unset):
        windows (list[HistorySummaryWindow] | Unset):
        wire_format (HistorySummaryRequestWireFormat | Unset):  Default: HistorySummaryRequestWireFormat.OBJECTS.
    """

    anchor_property: str
    end: datetime.datetime
    start: datetime.datetime
    group_by: list[str] | Unset = UNSET
    include_source_refs: bool | Unset = True
    projection: HistorySummaryProjection | None | Unset = UNSET
    timestamp_mode: HistorySummaryRequestTimestampMode | Unset = HistorySummaryRequestTimestampMode.ALL
    value_fields: list[HistorySummaryRequestValueFieldsType0Item] | None | Unset = UNSET
    windows: list[HistorySummaryWindow] | Unset = UNSET
    wire_format: HistorySummaryRequestWireFormat | Unset = HistorySummaryRequestWireFormat.OBJECTS

    def to_dict(self) -> dict[str, Any]:
        from ..models.history_summary_projection import HistorySummaryProjection  # noqa: PLC0415

        anchor_property = self.anchor_property

        end = self.end.isoformat()

        start = self.start.isoformat()

        group_by: list[str] | Unset = UNSET
        if not isinstance(self.group_by, Unset):
            group_by = self.group_by

        include_source_refs = self.include_source_refs

        projection: dict[str, Any] | None | Unset
        if isinstance(self.projection, Unset):
            projection = UNSET
        elif isinstance(self.projection, HistorySummaryProjection):
            projection = self.projection.to_dict()
        else:
            projection = self.projection

        timestamp_mode: str | Unset = UNSET
        if not isinstance(self.timestamp_mode, Unset):
            timestamp_mode = self.timestamp_mode.value

        value_fields: list[str] | None | Unset
        if isinstance(self.value_fields, Unset):
            value_fields = UNSET
        elif isinstance(self.value_fields, list):
            value_fields = []
            for value_fields_type_0_item_data in self.value_fields:
                value_fields_type_0_item = value_fields_type_0_item_data.value
                value_fields.append(value_fields_type_0_item)

        else:
            value_fields = self.value_fields

        windows: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.windows, Unset):
            windows = []
            for windows_item_data in self.windows:
                windows_item = windows_item_data.to_dict()
                windows.append(windows_item)

        wire_format: str | Unset = UNSET
        if not isinstance(self.wire_format, Unset):
            wire_format = self.wire_format.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "anchor_property": anchor_property,
                "end": end,
                "start": start,
            }
        )
        if group_by is not UNSET:
            field_dict["group_by"] = group_by
        if include_source_refs is not UNSET:
            field_dict["include_source_refs"] = include_source_refs
        if projection is not UNSET:
            field_dict["projection"] = projection
        if timestamp_mode is not UNSET:
            field_dict["timestamp_mode"] = timestamp_mode
        if value_fields is not UNSET:
            field_dict["value_fields"] = value_fields
        if windows is not UNSET:
            field_dict["windows"] = windows
        if wire_format is not UNSET:
            field_dict["wire_format"] = wire_format

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.history_summary_projection import HistorySummaryProjection  # noqa: PLC0415
        from ..models.history_summary_window import HistorySummaryWindow  # noqa: PLC0415

        d = dict(src_dict)
        anchor_property = d.pop("anchor_property")

        end = datetime.datetime.fromisoformat(d.pop("end"))

        start = datetime.datetime.fromisoformat(d.pop("start"))

        group_by = cast(list[str], d.pop("group_by", UNSET))

        include_source_refs = d.pop("include_source_refs", UNSET)

        def _parse_projection(data: object) -> HistorySummaryProjection | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "measures",
                    "transitions",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "measures" in data:
                    field_value = data["measures"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "transitions" in data:
                    field_value = data["transitions"]
                    pass

                projection_type_0 = HistorySummaryProjection.from_dict(data)

                return projection_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(HistorySummaryProjection | None | Unset, data)

        projection = _parse_projection(d.pop("projection", UNSET))

        _timestamp_mode = d.pop("timestamp_mode", UNSET)
        timestamp_mode: HistorySummaryRequestTimestampMode | Unset
        if isinstance(_timestamp_mode, Unset):
            timestamp_mode = UNSET
        else:
            timestamp_mode = HistorySummaryRequestTimestampMode(_timestamp_mode)

        def _parse_value_fields(data: object) -> list[HistorySummaryRequestValueFieldsType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                value_fields_type_0 = []
                _value_fields_type_0 = data
                for value_fields_type_0_item_data in _value_fields_type_0:
                    value_fields_type_0_item = HistorySummaryRequestValueFieldsType0Item(value_fields_type_0_item_data)

                    value_fields_type_0.append(value_fields_type_0_item)

                return value_fields_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[HistorySummaryRequestValueFieldsType0Item] | None | Unset, data)

        value_fields = _parse_value_fields(d.pop("value_fields", UNSET))

        _windows = d.pop("windows", UNSET)
        windows: list[HistorySummaryWindow] | Unset = UNSET
        if _windows is not UNSET:
            windows = []
            for windows_item_data in _windows:
                windows_item = HistorySummaryWindow.from_dict(windows_item_data)

                windows.append(windows_item)

        _wire_format = d.pop("wire_format", UNSET)
        wire_format: HistorySummaryRequestWireFormat | Unset
        if isinstance(_wire_format, Unset):
            wire_format = UNSET
        else:
            wire_format = HistorySummaryRequestWireFormat(_wire_format)

        history_summary_request = cls(
            anchor_property=anchor_property,
            end=end,
            start=start,
            group_by=group_by,
            include_source_refs=include_source_refs,
            projection=projection,
            timestamp_mode=timestamp_mode,
            value_fields=value_fields,
            windows=windows,
            wire_format=wire_format,
        )

        return history_summary_request
