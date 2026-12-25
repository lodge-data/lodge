from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.asset_collection_create_filter_state import AssetCollectionCreateFilterState


T = TypeVar("T", bound="AssetCollectionCreate")


@_attrs_define
class AssetCollectionCreate:
    """Request body for ``POST /projects/{project_id}/collections``.

    Attributes:
        name (str):
        color (None | str | Unset):
        description (None | str | Unset):
        filter_state (AssetCollectionCreateFilterState | Unset):
        visibility (str | Unset):  Default: 'project'.
    """

    name: str
    color: None | str | Unset = UNSET
    description: None | str | Unset = UNSET
    filter_state: AssetCollectionCreateFilterState | Unset = UNSET
    visibility: str | Unset = "project"
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        color: None | str | Unset
        if isinstance(self.color, Unset):
            color = UNSET
        else:
            color = self.color

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        filter_state: dict[str, Any] | Unset = UNSET
        if not isinstance(self.filter_state, Unset):
            filter_state = self.filter_state.to_dict()

        visibility = self.visibility

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
            }
        )
        if color is not UNSET:
            field_dict["color"] = color
        if description is not UNSET:
            field_dict["description"] = description
        if filter_state is not UNSET:
            field_dict["filter_state"] = filter_state
        if visibility is not UNSET:
            field_dict["visibility"] = visibility

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.asset_collection_create_filter_state import AssetCollectionCreateFilterState  # noqa: PLC0415

        d = dict(src_dict)
        name = d.pop("name")

        def _parse_color(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        color = _parse_color(d.pop("color", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        _filter_state = d.pop("filter_state", UNSET)
        filter_state: AssetCollectionCreateFilterState | Unset
        if isinstance(_filter_state, Unset):
            filter_state = UNSET
        else:
            filter_state = AssetCollectionCreateFilterState.from_dict(_filter_state)

        visibility = d.pop("visibility", UNSET)

        asset_collection_create = cls(
            name=name,
            color=color,
            description=description,
            filter_state=filter_state,
            visibility=visibility,
        )

        asset_collection_create.additional_properties = d
        return asset_collection_create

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
