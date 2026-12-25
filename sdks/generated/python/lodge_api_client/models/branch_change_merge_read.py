from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.branch_change_survivor_read import BranchChangeSurvivorRead


T = TypeVar("T", bound="BranchChangeMergeRead")


@_attrs_define
class BranchChangeMergeRead:
    """What identity resolution did to a changed entity on this branch.

    Attributes:
        absorbed_count (int | Unset):  Default: 0.
        merged_into (BranchChangeSurvivorRead | None | Unset):
        merged_into_hidden (bool | Unset):  Default: False.
    """

    absorbed_count: int | Unset = 0
    merged_into: BranchChangeSurvivorRead | None | Unset = UNSET
    merged_into_hidden: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.branch_change_survivor_read import BranchChangeSurvivorRead  # noqa: PLC0415

        absorbed_count = self.absorbed_count

        merged_into: dict[str, Any] | None | Unset
        if isinstance(self.merged_into, Unset):
            merged_into = UNSET
        elif isinstance(self.merged_into, BranchChangeSurvivorRead):
            merged_into = self.merged_into.to_dict()
        else:
            merged_into = self.merged_into

        merged_into_hidden = self.merged_into_hidden

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if absorbed_count is not UNSET:
            field_dict["absorbed_count"] = absorbed_count
        if merged_into is not UNSET:
            field_dict["merged_into"] = merged_into
        if merged_into_hidden is not UNSET:
            field_dict["merged_into_hidden"] = merged_into_hidden

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.branch_change_survivor_read import BranchChangeSurvivorRead  # noqa: PLC0415

        d = dict(src_dict)
        absorbed_count = d.pop("absorbed_count", UNSET)

        def _parse_merged_into(data: object) -> BranchChangeSurvivorRead | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                merged_into_type_0 = BranchChangeSurvivorRead.from_dict(data)

                return merged_into_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(BranchChangeSurvivorRead | None | Unset, data)

        merged_into = _parse_merged_into(d.pop("merged_into", UNSET))

        merged_into_hidden = d.pop("merged_into_hidden", UNSET)

        branch_change_merge_read = cls(
            absorbed_count=absorbed_count,
            merged_into=merged_into,
            merged_into_hidden=merged_into_hidden,
        )

        branch_change_merge_read.additional_properties = d
        return branch_change_merge_read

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
