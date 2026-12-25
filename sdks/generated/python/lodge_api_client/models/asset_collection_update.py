from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.asset_collection_update_filter_state_type_0 import AssetCollectionUpdateFilterStateType0


T = TypeVar("T", bound="AssetCollectionUpdate")


@_attrs_define
class AssetCollectionUpdate:
    """Patch body for ``PATCH /projects/{project_id}/collections/{collection_id}``.

    Attributes:
        color (None | str | Unset):
        description (None | str | Unset):
        filter_state (AssetCollectionUpdateFilterStateType0 | None | Unset):
        name (None | str | Unset):
        visibility (None | str | Unset):
    """

    color: None | str | Unset = UNSET
    description: None | str | Unset = UNSET
    filter_state: AssetCollectionUpdateFilterStateType0 | None | Unset = UNSET
    name: None | str | Unset = UNSET
    visibility: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.asset_collection_update_filter_state_type_0 import AssetCollectionUpdateFilterStateType0  # noqa: PLC0415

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

        filter_state: dict[str, Any] | None | Unset
        if isinstance(self.filter_state, Unset):
            filter_state = UNSET
        elif isinstance(self.filter_state, AssetCollectionUpdateFilterStateType0):
            filter_state = self.filter_state.to_dict()
        else:
            filter_state = self.filter_state

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        visibility: None | str | Unset
        if isinstance(self.visibility, Unset):
            visibility = UNSET
        else:
            visibility = self.visibility

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if color is not UNSET:
            field_dict["color"] = color
        if description is not UNSET:
            field_dict["description"] = description
        if filter_state is not UNSET:
            field_dict["filter_state"] = filter_state
        if name is not UNSET:
            field_dict["name"] = name
        if visibility is not UNSET:
            field_dict["visibility"] = visibility

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.asset_collection_update_filter_state_type_0 import AssetCollectionUpdateFilterStateType0  # noqa: PLC0415

        d = dict(src_dict)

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

        def _parse_filter_state(data: object) -> AssetCollectionUpdateFilterStateType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                filter_state_type_0 = AssetCollectionUpdateFilterStateType0.from_dict(data)

                return filter_state_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AssetCollectionUpdateFilterStateType0 | None | Unset, data)

        filter_state = _parse_filter_state(d.pop("filter_state", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_visibility(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        visibility = _parse_visibility(d.pop("visibility", UNSET))

        asset_collection_update = cls(
            color=color,
            description=description,
            filter_state=filter_state,
            name=name,
            visibility=visibility,
        )

        asset_collection_update.additional_properties = d
        return asset_collection_update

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
