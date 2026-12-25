from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ProjectBranchStageSkip")


@_attrs_define
class ProjectBranchStageSkip:
    """
    Attributes:
        display_name (str):
        id (UUID):
        reason (Literal['no current version'] | Unset):  Default: 'no current version'.
    """

    display_name: str
    id: UUID
    reason: Literal["no current version"] | Unset = "no current version"
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        id = str(self.id)

        reason = self.reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "id": id,
            }
        )
        if reason is not UNSET:
            field_dict["reason"] = reason

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        display_name = d.pop("display_name")

        id = UUID(d.pop("id"))

        reason = cast(Literal["no current version"] | Unset, d.pop("reason", UNSET))
        if reason != "no current version" and not isinstance(reason, Unset):
            raise ValueError(f"reason must match const 'no current version', got '{reason}'")

        project_branch_stage_skip = cls(
            display_name=display_name,
            id=id,
            reason=reason,
        )

        project_branch_stage_skip.additional_properties = d
        return project_branch_stage_skip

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
