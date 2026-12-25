from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="SpreadsheetWorkspaceCreate")


@_attrs_define
class SpreadsheetWorkspaceCreate:
    """
    Attributes:
        name (str):
        project_id (UUID):
        data_source_id (None | Unset | UUID):
        data_source_kind (str | Unset):  Default: 'blank'.
        description (None | str | Unset):
        source_document_id (None | Unset | UUID):
    """

    name: str
    project_id: UUID
    data_source_id: None | Unset | UUID = UNSET
    data_source_kind: str | Unset = "blank"
    description: None | str | Unset = UNSET
    source_document_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        project_id = str(self.project_id)

        data_source_id: None | str | Unset
        if isinstance(self.data_source_id, Unset):
            data_source_id = UNSET
        elif isinstance(self.data_source_id, UUID):
            data_source_id = str(self.data_source_id)
        else:
            data_source_id = self.data_source_id

        data_source_kind = self.data_source_kind

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        source_document_id: None | str | Unset
        if isinstance(self.source_document_id, Unset):
            source_document_id = UNSET
        elif isinstance(self.source_document_id, UUID):
            source_document_id = str(self.source_document_id)
        else:
            source_document_id = self.source_document_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "project_id": project_id,
            }
        )
        if data_source_id is not UNSET:
            field_dict["data_source_id"] = data_source_id
        if data_source_kind is not UNSET:
            field_dict["data_source_kind"] = data_source_kind
        if description is not UNSET:
            field_dict["description"] = description
        if source_document_id is not UNSET:
            field_dict["source_document_id"] = source_document_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        def _parse_data_source_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                data_source_id_type_0 = UUID(data)

                return data_source_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        data_source_id = _parse_data_source_id(d.pop("data_source_id", UNSET))

        data_source_kind = d.pop("data_source_kind", UNSET)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_source_document_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_document_id_type_0 = UUID(data)

                return source_document_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        source_document_id = _parse_source_document_id(d.pop("source_document_id", UNSET))

        spreadsheet_workspace_create = cls(
            name=name,
            project_id=project_id,
            data_source_id=data_source_id,
            data_source_kind=data_source_kind,
            description=description,
            source_document_id=source_document_id,
        )

        spreadsheet_workspace_create.additional_properties = d
        return spreadsheet_workspace_create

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
