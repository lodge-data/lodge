from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="BranchChangeSourceWritebackRead")


@_attrs_define
class BranchChangeSourceWritebackRead:
    """
    Attributes:
        id (UUID):
        property_name (str):
        connector_type (None | str | Unset):
        location (None | str | Unset):
        location_url (None | str | Unset):
        lodge_value (Any | Unset):
        read_value (Any | Unset):
        reason (None | str | Unset):
        source_value (Any | Unset):
    """

    id: UUID
    property_name: str
    connector_type: None | str | Unset = UNSET
    location: None | str | Unset = UNSET
    location_url: None | str | Unset = UNSET
    lodge_value: Any | Unset = UNSET
    read_value: Any | Unset = UNSET
    reason: None | str | Unset = UNSET
    source_value: Any | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        property_name = self.property_name

        connector_type: None | str | Unset
        if isinstance(self.connector_type, Unset):
            connector_type = UNSET
        else:
            connector_type = self.connector_type

        location: None | str | Unset
        if isinstance(self.location, Unset):
            location = UNSET
        else:
            location = self.location

        location_url: None | str | Unset
        if isinstance(self.location_url, Unset):
            location_url = UNSET
        else:
            location_url = self.location_url

        lodge_value = self.lodge_value

        read_value = self.read_value

        reason: None | str | Unset
        if isinstance(self.reason, Unset):
            reason = UNSET
        else:
            reason = self.reason

        source_value = self.source_value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "property_name": property_name,
            }
        )
        if connector_type is not UNSET:
            field_dict["connector_type"] = connector_type
        if location is not UNSET:
            field_dict["location"] = location
        if location_url is not UNSET:
            field_dict["location_url"] = location_url
        if lodge_value is not UNSET:
            field_dict["lodge_value"] = lodge_value
        if read_value is not UNSET:
            field_dict["read_value"] = read_value
        if reason is not UNSET:
            field_dict["reason"] = reason
        if source_value is not UNSET:
            field_dict["source_value"] = source_value

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        property_name = d.pop("property_name")

        def _parse_connector_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        connector_type = _parse_connector_type(d.pop("connector_type", UNSET))

        def _parse_location(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        location = _parse_location(d.pop("location", UNSET))

        def _parse_location_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        location_url = _parse_location_url(d.pop("location_url", UNSET))

        lodge_value = d.pop("lodge_value", UNSET)

        read_value = d.pop("read_value", UNSET)

        def _parse_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        reason = _parse_reason(d.pop("reason", UNSET))

        source_value = d.pop("source_value", UNSET)

        branch_change_source_writeback_read = cls(
            id=id,
            property_name=property_name,
            connector_type=connector_type,
            location=location,
            location_url=location_url,
            lodge_value=lodge_value,
            read_value=read_value,
            reason=reason,
            source_value=source_value,
        )

        branch_change_source_writeback_read.additional_properties = d
        return branch_change_source_writeback_read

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
