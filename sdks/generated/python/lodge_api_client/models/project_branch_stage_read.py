from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.project_branch_stage_skip import ProjectBranchStageSkip


T = TypeVar("T", bound="ProjectBranchStageRead")


@_attrs_define
class ProjectBranchStageRead:
    """
    Attributes:
        applied (int):
        skipped (list[ProjectBranchStageSkip]):
        staged (bool):
        hidden_skipped (int | Unset):  Default: 0.
    """

    applied: int
    skipped: list[ProjectBranchStageSkip]
    staged: bool
    hidden_skipped: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        applied = self.applied

        skipped = []
        for skipped_item_data in self.skipped:
            skipped_item = skipped_item_data.to_dict()
            skipped.append(skipped_item)

        staged = self.staged

        hidden_skipped = self.hidden_skipped

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "applied": applied,
                "skipped": skipped,
                "staged": staged,
            }
        )
        if hidden_skipped is not UNSET:
            field_dict["hidden_skipped"] = hidden_skipped

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.project_branch_stage_skip import ProjectBranchStageSkip  # noqa: PLC0415

        d = dict(src_dict)
        applied = d.pop("applied")

        skipped = []
        _skipped = d.pop("skipped")
        for skipped_item_data in _skipped:
            skipped_item = ProjectBranchStageSkip.from_dict(skipped_item_data)

            skipped.append(skipped_item)

        staged = d.pop("staged")

        hidden_skipped = d.pop("hidden_skipped", UNSET)

        project_branch_stage_read = cls(
            applied=applied,
            skipped=skipped,
            staged=staged,
            hidden_skipped=hidden_skipped,
        )

        project_branch_stage_read.additional_properties = d
        return project_branch_stage_read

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
