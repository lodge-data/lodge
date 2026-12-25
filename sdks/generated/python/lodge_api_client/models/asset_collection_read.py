from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.asset_collection_read_filter_state import AssetCollectionReadFilterState


T = TypeVar("T", bound="AssetCollectionRead")


@_attrs_define
class AssetCollectionRead:
    """Response payload for a single collection.

    Attributes:
        color (None | str):
        created_at (datetime.datetime):
        created_by (UUID):
        description (None | str):
        filter_state (AssetCollectionReadFilterState):
        id (UUID):
        name (str):
        project_id (UUID):
        updated_at (datetime.datetime):
        visibility (str):
        archived_at (datetime.datetime | None | Unset):
    """

    color: None | str
    created_at: datetime.datetime
    created_by: UUID
    description: None | str
    filter_state: AssetCollectionReadFilterState
    id: UUID
    name: str
    project_id: UUID
    updated_at: datetime.datetime
    visibility: str
    archived_at: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        color: None | str
        color = self.color

        created_at = self.created_at.isoformat()

        created_by = str(self.created_by)

        description: None | str
        description = self.description

        filter_state = self.filter_state.to_dict()

        id = str(self.id)

        name = self.name

        project_id = str(self.project_id)

        updated_at = self.updated_at.isoformat()

        visibility = self.visibility

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "color": color,
                "created_at": created_at,
                "created_by": created_by,
                "description": description,
                "filter_state": filter_state,
                "id": id,
                "name": name,
                "project_id": project_id,
                "updated_at": updated_at,
                "visibility": visibility,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.asset_collection_read_filter_state import AssetCollectionReadFilterState  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_color(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        color = _parse_color(d.pop("color"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        created_by = UUID(d.pop("created_by"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        filter_state = AssetCollectionReadFilterState.from_dict(d.pop("filter_state"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        visibility = d.pop("visibility")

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

        asset_collection_read = cls(
            color=color,
            created_at=created_at,
            created_by=created_by,
            description=description,
            filter_state=filter_state,
            id=id,
            name=name,
            project_id=project_id,
            updated_at=updated_at,
            visibility=visibility,
            archived_at=archived_at,
        )

        asset_collection_read.additional_properties = d
        return asset_collection_read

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
