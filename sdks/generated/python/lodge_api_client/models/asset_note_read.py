from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AssetNoteRead")


@_attrs_define
class AssetNoteRead:
    """Response payload for a single note.

    Attributes:
        asset_id (UUID):
        asset_kind (str):
        body (str):
        created_at (datetime.datetime):
        id (UUID):
        project_id (UUID):
        updated_at (datetime.datetime):
        updated_by (None | UUID):
        version (int):
    """

    asset_id: UUID
    asset_kind: str
    body: str
    created_at: datetime.datetime
    id: UUID
    project_id: UUID
    updated_at: datetime.datetime
    updated_by: None | UUID
    version: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_id = str(self.asset_id)

        asset_kind = self.asset_kind

        body = self.body

        created_at = self.created_at.isoformat()

        id = str(self.id)

        project_id = str(self.project_id)

        updated_at = self.updated_at.isoformat()

        updated_by: None | str
        if isinstance(self.updated_by, UUID):
            updated_by = str(self.updated_by)
        else:
            updated_by = self.updated_by

        version = self.version

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "body": body,
                "created_at": created_at,
                "id": id,
                "project_id": project_id,
                "updated_at": updated_at,
                "updated_by": updated_by,
                "version": version,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_id = UUID(d.pop("asset_id"))

        asset_kind = d.pop("asset_kind")

        body = d.pop("body")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        project_id = UUID(d.pop("project_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_updated_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                updated_by_type_0 = UUID(data)

                return updated_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        updated_by = _parse_updated_by(d.pop("updated_by"))

        version = d.pop("version")

        asset_note_read = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            body=body,
            created_at=created_at,
            id=id,
            project_id=project_id,
            updated_at=updated_at,
            updated_by=updated_by,
            version=version,
        )

        asset_note_read.additional_properties = d
        return asset_note_read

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
