from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ProjectBranchLeftoversRead")


@_attrs_define
class ProjectBranchLeftoversRead:
    """Uncommitted changes a merge left out of Main, like ``git status`` after it.

    Attributes:
        changes (int):
        examples (list[str] | Unset):
        recovered_branch_id (None | Unset | UUID):
    """

    changes: int
    examples: list[str] | Unset = UNSET
    recovered_branch_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        changes = self.changes

        examples: list[str] | Unset = UNSET
        if not isinstance(self.examples, Unset):
            examples = self.examples

        recovered_branch_id: None | str | Unset
        if isinstance(self.recovered_branch_id, Unset):
            recovered_branch_id = UNSET
        elif isinstance(self.recovered_branch_id, UUID):
            recovered_branch_id = str(self.recovered_branch_id)
        else:
            recovered_branch_id = self.recovered_branch_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "changes": changes,
            }
        )
        if examples is not UNSET:
            field_dict["examples"] = examples
        if recovered_branch_id is not UNSET:
            field_dict["recovered_branch_id"] = recovered_branch_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        changes = d.pop("changes")

        examples = cast(list[str], d.pop("examples", UNSET))

        def _parse_recovered_branch_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                recovered_branch_id_type_0 = UUID(data)

                return recovered_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        recovered_branch_id = _parse_recovered_branch_id(d.pop("recovered_branch_id", UNSET))

        project_branch_leftovers_read = cls(
            changes=changes,
            examples=examples,
            recovered_branch_id=recovered_branch_id,
        )

        project_branch_leftovers_read.additional_properties = d
        return project_branch_leftovers_read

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
