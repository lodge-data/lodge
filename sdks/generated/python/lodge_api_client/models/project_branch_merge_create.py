from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ProjectBranchMergeCreate")


@_attrs_define
class ProjectBranchMergeCreate:
    """Merge the branch's latest commit into Main, as Check & merge does.

    Attributes:
        acknowledge_dependents (bool | Unset):  Default: False.
        acknowledge_overlaps (bool | Unset):  Default: False.
        expected_commit_id (None | Unset | UUID):
        leave_uncommitted (int | None | Unset):
    """

    acknowledge_dependents: bool | Unset = False
    acknowledge_overlaps: bool | Unset = False
    expected_commit_id: None | Unset | UUID = UNSET
    leave_uncommitted: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        acknowledge_dependents = self.acknowledge_dependents

        acknowledge_overlaps = self.acknowledge_overlaps

        expected_commit_id: None | str | Unset
        if isinstance(self.expected_commit_id, Unset):
            expected_commit_id = UNSET
        elif isinstance(self.expected_commit_id, UUID):
            expected_commit_id = str(self.expected_commit_id)
        else:
            expected_commit_id = self.expected_commit_id

        leave_uncommitted: int | None | Unset
        if isinstance(self.leave_uncommitted, Unset):
            leave_uncommitted = UNSET
        else:
            leave_uncommitted = self.leave_uncommitted

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if acknowledge_dependents is not UNSET:
            field_dict["acknowledge_dependents"] = acknowledge_dependents
        if acknowledge_overlaps is not UNSET:
            field_dict["acknowledge_overlaps"] = acknowledge_overlaps
        if expected_commit_id is not UNSET:
            field_dict["expected_commit_id"] = expected_commit_id
        if leave_uncommitted is not UNSET:
            field_dict["leave_uncommitted"] = leave_uncommitted

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        acknowledge_dependents = d.pop("acknowledge_dependents", UNSET)

        acknowledge_overlaps = d.pop("acknowledge_overlaps", UNSET)

        def _parse_expected_commit_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                expected_commit_id_type_0 = UUID(data)

                return expected_commit_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        expected_commit_id = _parse_expected_commit_id(d.pop("expected_commit_id", UNSET))

        def _parse_leave_uncommitted(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        leave_uncommitted = _parse_leave_uncommitted(d.pop("leave_uncommitted", UNSET))

        project_branch_merge_create = cls(
            acknowledge_dependents=acknowledge_dependents,
            acknowledge_overlaps=acknowledge_overlaps,
            expected_commit_id=expected_commit_id,
            leave_uncommitted=leave_uncommitted,
        )

        project_branch_merge_create.additional_properties = d
        return project_branch_merge_create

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
