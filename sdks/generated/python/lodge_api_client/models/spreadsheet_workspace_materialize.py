from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.spreadsheet_workspace_materialize_state_json_type_0 import (
        SpreadsheetWorkspaceMaterializeStateJsonType0,
    )


T = TypeVar("T", bound="SpreadsheetWorkspaceMaterialize")


@_attrs_define
class SpreadsheetWorkspaceMaterialize:
    """Optional visible workbook snapshot for a stable materialize action.

    Attributes:
        state_json (None | SpreadsheetWorkspaceMaterializeStateJsonType0 | Unset):
    """

    state_json: None | SpreadsheetWorkspaceMaterializeStateJsonType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.spreadsheet_workspace_materialize_state_json_type_0 import (
            SpreadsheetWorkspaceMaterializeStateJsonType0,  # noqa: PLC0415
        )

        state_json: dict[str, Any] | None | Unset
        if isinstance(self.state_json, Unset):
            state_json = UNSET
        elif isinstance(self.state_json, SpreadsheetWorkspaceMaterializeStateJsonType0):
            state_json = self.state_json.to_dict()
        else:
            state_json = self.state_json

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if state_json is not UNSET:
            field_dict["state_json"] = state_json

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.spreadsheet_workspace_materialize_state_json_type_0 import (
            SpreadsheetWorkspaceMaterializeStateJsonType0,  # noqa: PLC0415
        )

        d = dict(src_dict)

        def _parse_state_json(data: object) -> None | SpreadsheetWorkspaceMaterializeStateJsonType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                state_json_type_0 = SpreadsheetWorkspaceMaterializeStateJsonType0.from_dict(data)

                return state_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | SpreadsheetWorkspaceMaterializeStateJsonType0 | Unset, data)

        state_json = _parse_state_json(d.pop("state_json", UNSET))

        spreadsheet_workspace_materialize = cls(
            state_json=state_json,
        )

        spreadsheet_workspace_materialize.additional_properties = d
        return spreadsheet_workspace_materialize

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
