from __future__ import annotations

from collections.abc import Mapping
from io import BytesIO
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from .. import types
from ..types import UNSET, File, Unset

T = TypeVar("T", bound="UploadTableBody")


@_attrs_define
class UploadTableBody:
    """
    Attributes:
        file (File):
        project_id (UUID):
        append_to_table_id (None | Unset | UUID):
        display_name (str | Unset):  Default: ''.
        replace_table_id (None | Unset | UUID):
    """

    file: File
    project_id: UUID
    append_to_table_id: None | Unset | UUID = UNSET
    display_name: str | Unset = ""
    replace_table_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        file = self.file.to_tuple()

        project_id = str(self.project_id)

        append_to_table_id: None | str | Unset
        if isinstance(self.append_to_table_id, Unset):
            append_to_table_id = UNSET
        elif isinstance(self.append_to_table_id, UUID):
            append_to_table_id = str(self.append_to_table_id)
        else:
            append_to_table_id = self.append_to_table_id

        display_name = self.display_name

        replace_table_id: None | str | Unset
        if isinstance(self.replace_table_id, Unset):
            replace_table_id = UNSET
        elif isinstance(self.replace_table_id, UUID):
            replace_table_id = str(self.replace_table_id)
        else:
            replace_table_id = self.replace_table_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "file": file,
                "project_id": project_id,
            }
        )
        if append_to_table_id is not UNSET:
            field_dict["append_to_table_id"] = append_to_table_id
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if replace_table_id is not UNSET:
            field_dict["replace_table_id"] = replace_table_id

        return field_dict

    def to_multipart(self) -> types.RequestFiles:
        files: types.RequestFiles = []

        files.append(("file", self.file.to_tuple()))

        files.append(("project_id", (None, str(self.project_id), "text/plain")))

        if not isinstance(self.append_to_table_id, Unset):
            if isinstance(self.append_to_table_id, UUID):
                files.append(("append_to_table_id", (None, str(self.append_to_table_id), "text/plain")))
            else:
                files.append(("append_to_table_id", (None, str(self.append_to_table_id).encode(), "text/plain")))

        if not isinstance(self.display_name, Unset):
            files.append(("display_name", (None, str(self.display_name).encode(), "text/plain")))

        if not isinstance(self.replace_table_id, Unset):
            if isinstance(self.replace_table_id, UUID):
                files.append(("replace_table_id", (None, str(self.replace_table_id), "text/plain")))
            else:
                files.append(("replace_table_id", (None, str(self.replace_table_id).encode(), "text/plain")))

        for prop_name, prop in self.additional_properties.items():
            files.append((prop_name, (None, str(prop).encode(), "text/plain")))

        return files

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        file = File(payload=BytesIO(d.pop("file")))

        project_id = UUID(d.pop("project_id"))

        def _parse_append_to_table_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                append_to_table_id_type_0 = UUID(data)

                return append_to_table_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        append_to_table_id = _parse_append_to_table_id(d.pop("append_to_table_id", UNSET))

        display_name = d.pop("display_name", UNSET)

        def _parse_replace_table_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                replace_table_id_type_0 = UUID(data)

                return replace_table_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        replace_table_id = _parse_replace_table_id(d.pop("replace_table_id", UNSET))

        upload_table_body = cls(
            file=file,
            project_id=project_id,
            append_to_table_id=append_to_table_id,
            display_name=display_name,
            replace_table_id=replace_table_id,
        )

        upload_table_body.additional_properties = d
        return upload_table_body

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
