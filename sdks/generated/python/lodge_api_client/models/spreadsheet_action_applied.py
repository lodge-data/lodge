from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.spreadsheet_action_applied_state_json import SpreadsheetActionAppliedStateJson
    from ..models.spreadsheet_workspace_read import SpreadsheetWorkspaceRead


T = TypeVar("T", bound="SpreadsheetActionApplied")


@_attrs_define
class SpreadsheetActionApplied:
    """Result of one workbook action.

    Actions add their own keys beside these (for example the created sheet
    or chart), so the object is open.

        Attributes:
            affected_sheets (list[str]):
            applied_action (str):
            state_json (SpreadsheetActionAppliedStateJson): Workbook state after the action.
            state_version (int):
            warnings (list[str]):
            workspace (SpreadsheetWorkspaceRead):
            workspace_id (UUID):
    """

    affected_sheets: list[str]
    applied_action: str
    state_json: SpreadsheetActionAppliedStateJson
    state_version: int
    warnings: list[str]
    workspace: SpreadsheetWorkspaceRead
    workspace_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        affected_sheets = self.affected_sheets

        applied_action = self.applied_action

        state_json = self.state_json.to_dict()

        state_version = self.state_version

        warnings = self.warnings

        workspace = self.workspace.to_dict()

        workspace_id = str(self.workspace_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "affected_sheets": affected_sheets,
                "applied_action": applied_action,
                "state_json": state_json,
                "state_version": state_version,
                "warnings": warnings,
                "workspace": workspace,
                "workspace_id": workspace_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.spreadsheet_action_applied_state_json import SpreadsheetActionAppliedStateJson  # noqa: PLC0415
        from ..models.spreadsheet_workspace_read import SpreadsheetWorkspaceRead  # noqa: PLC0415

        d = dict(src_dict)
        affected_sheets = cast(list[str], d.pop("affected_sheets"))

        applied_action = d.pop("applied_action")

        state_json = SpreadsheetActionAppliedStateJson.from_dict(d.pop("state_json"))

        state_version = d.pop("state_version")

        warnings = cast(list[str], d.pop("warnings"))

        workspace = SpreadsheetWorkspaceRead.from_dict(d.pop("workspace"))

        workspace_id = UUID(d.pop("workspace_id"))

        spreadsheet_action_applied = cls(
            affected_sheets=affected_sheets,
            applied_action=applied_action,
            state_json=state_json,
            state_version=state_version,
            warnings=warnings,
            workspace=workspace,
            workspace_id=workspace_id,
        )

        spreadsheet_action_applied.additional_properties = d
        return spreadsheet_action_applied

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
