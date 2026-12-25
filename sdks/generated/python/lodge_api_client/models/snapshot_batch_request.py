from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.history_summary_request import HistorySummaryRequest
    from ..models.time_series_cohort_request import TimeSeriesCohortRequest


T = TypeVar("T", bound="SnapshotBatchRequest")


@_attrs_define
class SnapshotBatchRequest:
    """
    Attributes:
        as_of (datetime.datetime):
        cohort (None | TimeSeriesCohortRequest | Unset):
        entity_ids (list[UUID] | Unset):
        history_summary (HistorySummaryRequest | None | Unset):
        include_history (bool | Unset):  Default: False.
        include_snapshot (bool | Unset):  Default: True.
        property_names (list[str] | None | Unset):
    """

    as_of: datetime.datetime
    cohort: None | TimeSeriesCohortRequest | Unset = UNSET
    entity_ids: list[UUID] | Unset = UNSET
    history_summary: HistorySummaryRequest | None | Unset = UNSET
    include_history: bool | Unset = False
    include_snapshot: bool | Unset = True
    property_names: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.history_summary_request import HistorySummaryRequest  # noqa: PLC0415
        from ..models.time_series_cohort_request import TimeSeriesCohortRequest  # noqa: PLC0415

        as_of = self.as_of.isoformat()

        cohort: dict[str, Any] | None | Unset
        if isinstance(self.cohort, Unset):
            cohort = UNSET
        elif isinstance(self.cohort, TimeSeriesCohortRequest):
            cohort = self.cohort.to_dict()
        else:
            cohort = self.cohort

        entity_ids: list[str] | Unset = UNSET
        if not isinstance(self.entity_ids, Unset):
            entity_ids = []
            for entity_ids_item_data in self.entity_ids:
                entity_ids_item = str(entity_ids_item_data)
                entity_ids.append(entity_ids_item)

        history_summary: dict[str, Any] | None | Unset
        if isinstance(self.history_summary, Unset):
            history_summary = UNSET
        elif isinstance(self.history_summary, HistorySummaryRequest):
            history_summary = self.history_summary.to_dict()
        else:
            history_summary = self.history_summary

        include_history = self.include_history

        include_snapshot = self.include_snapshot

        property_names: list[str] | None | Unset
        if isinstance(self.property_names, Unset):
            property_names = UNSET
        elif isinstance(self.property_names, list):
            property_names = self.property_names

        else:
            property_names = self.property_names

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "as_of": as_of,
            }
        )
        if cohort is not UNSET:
            field_dict["cohort"] = cohort
        if entity_ids is not UNSET:
            field_dict["entity_ids"] = entity_ids
        if history_summary is not UNSET:
            field_dict["history_summary"] = history_summary
        if include_history is not UNSET:
            field_dict["include_history"] = include_history
        if include_snapshot is not UNSET:
            field_dict["include_snapshot"] = include_snapshot
        if property_names is not UNSET:
            field_dict["property_names"] = property_names

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.history_summary_request import HistorySummaryRequest  # noqa: PLC0415
        from ..models.time_series_cohort_request import TimeSeriesCohortRequest  # noqa: PLC0415

        d = dict(src_dict)
        as_of = datetime.datetime.fromisoformat(d.pop("as_of"))

        def _parse_cohort(data: object) -> None | TimeSeriesCohortRequest | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                cohort_type_0 = TimeSeriesCohortRequest.from_dict(data)

                return cohort_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeSeriesCohortRequest | Unset, data)

        cohort = _parse_cohort(d.pop("cohort", UNSET))

        _entity_ids = d.pop("entity_ids", UNSET)
        entity_ids: list[UUID] | Unset = UNSET
        if _entity_ids is not UNSET:
            entity_ids = []
            for entity_ids_item_data in _entity_ids:
                entity_ids_item = UUID(entity_ids_item_data)

                entity_ids.append(entity_ids_item)

        def _parse_history_summary(data: object) -> HistorySummaryRequest | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "anchor_property",
                    "end",
                    "group_by",
                    "include_source_refs",
                    "projection",
                    "start",
                    "timestamp_mode",
                    "value_fields",
                    "windows",
                    "wire_format",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "anchor_property" not in data:
                    raise TypeError("Missing required response field")
                if "anchor_property" in data:
                    field_value = data["anchor_property"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "end" not in data:
                    raise TypeError("Missing required response field")
                if "end" in data:
                    field_value = data["end"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "group_by" in data:
                    field_value = data["group_by"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "include_source_refs" in data:
                    field_value = data["include_source_refs"]
                    if type(field_value) not in [bool]:
                        raise TypeError("Invalid response field type")
                if "projection" in data:
                    field_value = data["projection"]
                    pass
                if "start" not in data:
                    raise TypeError("Missing required response field")
                if "start" in data:
                    field_value = data["start"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "timestamp_mode" in data:
                    field_value = data["timestamp_mode"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "value_fields" in data:
                    field_value = data["value_fields"]
                    if type(field_value) not in [list, type(None)]:
                        raise TypeError("Invalid response field type")
                if "windows" in data:
                    field_value = data["windows"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "wire_format" in data:
                    field_value = data["wire_format"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")

                history_summary_type_0 = HistorySummaryRequest.from_dict(data)

                return history_summary_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(HistorySummaryRequest | None | Unset, data)

        history_summary = _parse_history_summary(d.pop("history_summary", UNSET))

        include_history = d.pop("include_history", UNSET)

        include_snapshot = d.pop("include_snapshot", UNSET)

        def _parse_property_names(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                property_names_type_0 = cast(list[str], data)

                return property_names_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        property_names = _parse_property_names(d.pop("property_names", UNSET))

        snapshot_batch_request = cls(
            as_of=as_of,
            cohort=cohort,
            entity_ids=entity_ids,
            history_summary=history_summary,
            include_history=include_history,
            include_snapshot=include_snapshot,
            property_names=property_names,
        )

        snapshot_batch_request.additional_properties = d
        return snapshot_batch_request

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
