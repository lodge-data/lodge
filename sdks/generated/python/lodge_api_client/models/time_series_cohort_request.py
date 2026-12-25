from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.time_series_cohort_request_view import TimeSeriesCohortRequestView
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.time_series_cohort_request_group_filters import TimeSeriesCohortRequestGroupFilters


T = TypeVar("T", bound="TimeSeriesCohortRequest")


@_attrs_define
class TimeSeriesCohortRequest:
    """
    Attributes:
        entity_type (str):
        cursor (None | Unset | UUID):
        fields (list[str] | Unset):
        group_filters (TimeSeriesCohortRequestGroupFilters | Unset):
        limit (int | Unset):  Default: 1000.
        prop (list[str] | Unset):
        view (TimeSeriesCohortRequestView | Unset):  Default: TimeSeriesCohortRequestView.FULL.
    """

    entity_type: str
    cursor: None | Unset | UUID = UNSET
    fields: list[str] | Unset = UNSET
    group_filters: TimeSeriesCohortRequestGroupFilters | Unset = UNSET
    limit: int | Unset = 1000
    prop: list[str] | Unset = UNSET
    view: TimeSeriesCohortRequestView | Unset = TimeSeriesCohortRequestView.FULL
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_type = self.entity_type

        cursor: None | str | Unset
        if isinstance(self.cursor, Unset):
            cursor = UNSET
        elif isinstance(self.cursor, UUID):
            cursor = str(self.cursor)
        else:
            cursor = self.cursor

        fields: list[str] | Unset = UNSET
        if not isinstance(self.fields, Unset):
            fields = self.fields

        group_filters: dict[str, Any] | Unset = UNSET
        if not isinstance(self.group_filters, Unset):
            group_filters = self.group_filters.to_dict()

        limit = self.limit

        prop: list[str] | Unset = UNSET
        if not isinstance(self.prop, Unset):
            prop = self.prop

        view: str | Unset = UNSET
        if not isinstance(self.view, Unset):
            view = self.view.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_type": entity_type,
            }
        )
        if cursor is not UNSET:
            field_dict["cursor"] = cursor
        if fields is not UNSET:
            field_dict["fields"] = fields
        if group_filters is not UNSET:
            field_dict["group_filters"] = group_filters
        if limit is not UNSET:
            field_dict["limit"] = limit
        if prop is not UNSET:
            field_dict["prop"] = prop
        if view is not UNSET:
            field_dict["view"] = view

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.time_series_cohort_request_group_filters import TimeSeriesCohortRequestGroupFilters  # noqa: PLC0415

        d = dict(src_dict)
        entity_type = d.pop("entity_type")

        def _parse_cursor(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                cursor_type_0 = UUID(data)

                return cursor_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        cursor = _parse_cursor(d.pop("cursor", UNSET))

        fields = cast(list[str], d.pop("fields", UNSET))

        _group_filters = d.pop("group_filters", UNSET)
        group_filters: TimeSeriesCohortRequestGroupFilters | Unset
        if isinstance(_group_filters, Unset):
            group_filters = UNSET
        else:
            group_filters = TimeSeriesCohortRequestGroupFilters.from_dict(_group_filters)

        limit = d.pop("limit", UNSET)

        prop = cast(list[str], d.pop("prop", UNSET))

        _view = d.pop("view", UNSET)
        view: TimeSeriesCohortRequestView | Unset
        if isinstance(_view, Unset):
            view = UNSET
        else:
            view = TimeSeriesCohortRequestView(_view)

        time_series_cohort_request = cls(
            entity_type=entity_type,
            cursor=cursor,
            fields=fields,
            group_filters=group_filters,
            limit=limit,
            prop=prop,
            view=view,
        )

        time_series_cohort_request.additional_properties = d
        return time_series_cohort_request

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
