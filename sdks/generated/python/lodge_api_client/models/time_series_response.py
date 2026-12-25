from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.time_series_response_granularity import TimeSeriesResponseGranularity

if TYPE_CHECKING:
    from ..models.time_series_point import TimeSeriesPoint


T = TypeVar("T", bound="TimeSeriesResponse")


@_attrs_define
class TimeSeriesResponse:
    """
    Attributes:
        datatable_id (None | UUID):
        end (datetime.datetime):
        entity_id (UUID):
        granularity (TimeSeriesResponseGranularity):
        point_count (int):
        points (list[TimeSeriesPoint]):
        property_name (str):
        source_kind (str):
        start (datetime.datetime):
        timestamp_column (None | str):
        truncated (bool):
        value_column (None | str):
        value_type (str):
    """

    datatable_id: None | UUID
    end: datetime.datetime
    entity_id: UUID
    granularity: TimeSeriesResponseGranularity
    point_count: int
    points: list[TimeSeriesPoint]
    property_name: str
    source_kind: str
    start: datetime.datetime
    timestamp_column: None | str
    truncated: bool
    value_column: None | str
    value_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        datatable_id: None | str
        if isinstance(self.datatable_id, UUID):
            datatable_id = str(self.datatable_id)
        else:
            datatable_id = self.datatable_id

        end = self.end.isoformat()

        entity_id = str(self.entity_id)

        granularity = self.granularity.value

        point_count = self.point_count

        points = []
        for points_item_data in self.points:
            points_item = points_item_data.to_dict()
            points.append(points_item)

        property_name = self.property_name

        source_kind = self.source_kind

        start = self.start.isoformat()

        timestamp_column: None | str
        timestamp_column = self.timestamp_column

        truncated = self.truncated

        value_column: None | str
        value_column = self.value_column

        value_type = self.value_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "datatable_id": datatable_id,
                "end": end,
                "entity_id": entity_id,
                "granularity": granularity,
                "point_count": point_count,
                "points": points,
                "property_name": property_name,
                "source_kind": source_kind,
                "start": start,
                "timestamp_column": timestamp_column,
                "truncated": truncated,
                "value_column": value_column,
                "value_type": value_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.time_series_point import TimeSeriesPoint  # noqa: PLC0415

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

        end = datetime.datetime.fromisoformat(d.pop("end"))

        entity_id = UUID(d.pop("entity_id"))

        granularity = TimeSeriesResponseGranularity(d.pop("granularity"))

        point_count = d.pop("point_count")

        points = []
        _points = d.pop("points")
        for points_item_data in _points:
            points_item = TimeSeriesPoint.from_dict(points_item_data)

            points.append(points_item)

        property_name = d.pop("property_name")

        source_kind = d.pop("source_kind")

        start = datetime.datetime.fromisoformat(d.pop("start"))

        def _parse_timestamp_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        timestamp_column = _parse_timestamp_column(d.pop("timestamp_column"))

        truncated = d.pop("truncated")

        def _parse_value_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        value_column = _parse_value_column(d.pop("value_column"))

        value_type = d.pop("value_type")

        time_series_response = cls(
            datatable_id=datatable_id,
            end=end,
            entity_id=entity_id,
            granularity=granularity,
            point_count=point_count,
            points=points,
            property_name=property_name,
            source_kind=source_kind,
            start=start,
            timestamp_column=timestamp_column,
            truncated=truncated,
            value_column=value_column,
            value_type=value_type,
        )

        time_series_response.additional_properties = d
        return time_series_response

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
