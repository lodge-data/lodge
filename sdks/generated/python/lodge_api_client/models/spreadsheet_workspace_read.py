from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.spreadsheet_workspace_read_state_json import SpreadsheetWorkspaceReadStateJson


T = TypeVar("T", bound="SpreadsheetWorkspaceRead")


@_attrs_define
class SpreadsheetWorkspaceRead:
    """
    Attributes:
        created_at (datetime.datetime):
        data_source_kind (str):
        id (UUID):
        name (str):
        project_id (UUID):
        state_json (SpreadsheetWorkspaceReadStateJson):
        updated_at (datetime.datetime):
        archived_at (datetime.datetime | None | Unset):
        data_source_id (None | Unset | UUID):
        description (None | str | Unset):
        project_branch_id (None | Unset | UUID):
        source_document_id (None | Unset | UUID):
    """

    created_at: datetime.datetime
    data_source_kind: str
    id: UUID
    name: str
    project_id: UUID
    state_json: SpreadsheetWorkspaceReadStateJson
    updated_at: datetime.datetime
    archived_at: datetime.datetime | None | Unset = UNSET
    data_source_id: None | Unset | UUID = UNSET
    description: None | str | Unset = UNSET
    project_branch_id: None | Unset | UUID = UNSET
    source_document_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created_at = self.created_at.isoformat()

        data_source_kind = self.data_source_kind

        id = str(self.id)

        name = self.name

        project_id = str(self.project_id)

        state_json = self.state_json.to_dict()

        updated_at = self.updated_at.isoformat()

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        data_source_id: None | str | Unset
        if isinstance(self.data_source_id, Unset):
            data_source_id = UNSET
        elif isinstance(self.data_source_id, UUID):
            data_source_id = str(self.data_source_id)
        else:
            data_source_id = self.data_source_id

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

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
                "created_at": created_at,
                "data_source_kind": data_source_kind,
                "id": id,
                "name": name,
                "project_id": project_id,
                "state_json": state_json,
                "updated_at": updated_at,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at
        if data_source_id is not UNSET:
            field_dict["data_source_id"] = data_source_id
        if description is not UNSET:
            field_dict["description"] = description
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id
        if source_document_id is not UNSET:
            field_dict["source_document_id"] = source_document_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.spreadsheet_workspace_read_state_json import SpreadsheetWorkspaceReadStateJson  # noqa: PLC0415

        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        data_source_kind = d.pop("data_source_kind")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        state_json = SpreadsheetWorkspaceReadStateJson.from_dict(d.pop("state_json"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_archived_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        archived_at = _parse_archived_at(d.pop("archived_at", UNSET))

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

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_project_branch_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id", UNSET))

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

        spreadsheet_workspace_read = cls(
            created_at=created_at,
            data_source_kind=data_source_kind,
            id=id,
            name=name,
            project_id=project_id,
            state_json=state_json,
            updated_at=updated_at,
            archived_at=archived_at,
            data_source_id=data_source_id,
            description=description,
            project_branch_id=project_branch_id,
            source_document_id=source_document_id,
        )

        spreadsheet_workspace_read.additional_properties = d
        return spreadsheet_workspace_read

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
