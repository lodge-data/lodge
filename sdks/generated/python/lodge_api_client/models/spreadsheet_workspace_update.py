from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.spreadsheet_workspace_update_state_json_type_0 import SpreadsheetWorkspaceUpdateStateJsonType0


T = TypeVar("T", bound="SpreadsheetWorkspaceUpdate")


@_attrs_define
class SpreadsheetWorkspaceUpdate:
    """Metadata + state update. Workbook cell edits land here in
    PATCH-with-full-state form for metadata and non-realtime clients.

        Attributes:
            description (None | str | Unset):
            name (None | str | Unset):
            state_json (None | SpreadsheetWorkspaceUpdateStateJsonType0 | Unset):
    """

    description: None | str | Unset = UNSET
    name: None | str | Unset = UNSET
    state_json: None | SpreadsheetWorkspaceUpdateStateJsonType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.spreadsheet_workspace_update_state_json_type_0 import SpreadsheetWorkspaceUpdateStateJsonType0  # noqa: PLC0415

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        state_json: dict[str, Any] | None | Unset
        if isinstance(self.state_json, Unset):
            state_json = UNSET
        elif isinstance(self.state_json, SpreadsheetWorkspaceUpdateStateJsonType0):
            state_json = self.state_json.to_dict()
        else:
            state_json = self.state_json

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if description is not UNSET:
            field_dict["description"] = description
        if name is not UNSET:
            field_dict["name"] = name
        if state_json is not UNSET:
            field_dict["state_json"] = state_json

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.spreadsheet_workspace_update_state_json_type_0 import SpreadsheetWorkspaceUpdateStateJsonType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_state_json(data: object) -> None | SpreadsheetWorkspaceUpdateStateJsonType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                state_json_type_0 = SpreadsheetWorkspaceUpdateStateJsonType0.from_dict(data)

                return state_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | SpreadsheetWorkspaceUpdateStateJsonType0 | Unset, data)

        state_json = _parse_state_json(d.pop("state_json", UNSET))

        spreadsheet_workspace_update = cls(
            description=description,
            name=name,
            state_json=state_json,
        )

        spreadsheet_workspace_update.additional_properties = d
        return spreadsheet_workspace_update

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
