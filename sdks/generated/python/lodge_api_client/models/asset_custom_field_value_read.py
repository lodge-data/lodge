from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AssetCustomFieldValueRead")


@_attrs_define
class AssetCustomFieldValueRead:
    """
    Attributes:
        asset_id (UUID):
        asset_kind (str):
        created_at (datetime.datetime):
        field_name (str):
        id (UUID):
        project_id (UUID):
        updated_at (datetime.datetime):
        updated_by (None | UUID):
        value (Any):
    """

    asset_id: UUID
    asset_kind: str
    created_at: datetime.datetime
    field_name: str
    id: UUID
    project_id: UUID
    updated_at: datetime.datetime
    updated_by: None | UUID
    value: Any
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_id = str(self.asset_id)

        asset_kind = self.asset_kind

        created_at = self.created_at.isoformat()

        field_name = self.field_name

        id = str(self.id)

        project_id = str(self.project_id)

        updated_at = self.updated_at.isoformat()

        updated_by: None | str
        if isinstance(self.updated_by, UUID):
            updated_by = str(self.updated_by)
        else:
            updated_by = self.updated_by

        value = self.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "created_at": created_at,
                "field_name": field_name,
                "id": id,
                "project_id": project_id,
                "updated_at": updated_at,
                "updated_by": updated_by,
                "value": value,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_id = UUID(d.pop("asset_id"))

        asset_kind = d.pop("asset_kind")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        field_name = d.pop("field_name")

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

        value = d.pop("value")

        asset_custom_field_value_read = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            created_at=created_at,
            field_name=field_name,
            id=id,
            project_id=project_id,
            updated_at=updated_at,
            updated_by=updated_by,
            value=value,
        )

        asset_custom_field_value_read.additional_properties = d
        return asset_custom_field_value_read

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
