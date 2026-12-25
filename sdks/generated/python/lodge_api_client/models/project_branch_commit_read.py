from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ProjectBranchCommitRead")


@_attrs_define
class ProjectBranchCommitRead:
    """
    Attributes:
        branch_id (UUID):
        created_at (datetime.datetime):
        created_by (None | UUID):
        id (UUID):
        message (str):
        parent_commit_id (None | UUID):
        tree_fingerprint (str):
        uncommitted_after (int | None | Unset):
    """

    branch_id: UUID
    created_at: datetime.datetime
    created_by: None | UUID
    id: UUID
    message: str
    parent_commit_id: None | UUID
    tree_fingerprint: str
    uncommitted_after: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        branch_id = str(self.branch_id)

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        id = str(self.id)

        message = self.message

        parent_commit_id: None | str
        if isinstance(self.parent_commit_id, UUID):
            parent_commit_id = str(self.parent_commit_id)
        else:
            parent_commit_id = self.parent_commit_id

        tree_fingerprint = self.tree_fingerprint

        uncommitted_after: int | None | Unset
        if isinstance(self.uncommitted_after, Unset):
            uncommitted_after = UNSET
        else:
            uncommitted_after = self.uncommitted_after

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "branch_id": branch_id,
                "created_at": created_at,
                "created_by": created_by,
                "id": id,
                "message": message,
                "parent_commit_id": parent_commit_id,
                "tree_fingerprint": tree_fingerprint,
            }
        )
        if uncommitted_after is not UNSET:
            field_dict["uncommitted_after"] = uncommitted_after

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        branch_id = UUID(d.pop("branch_id"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        id = UUID(d.pop("id"))

        message = d.pop("message")

        def _parse_parent_commit_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                parent_commit_id_type_0 = UUID(data)

                return parent_commit_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        parent_commit_id = _parse_parent_commit_id(d.pop("parent_commit_id"))

        tree_fingerprint = d.pop("tree_fingerprint")

        def _parse_uncommitted_after(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        uncommitted_after = _parse_uncommitted_after(d.pop("uncommitted_after", UNSET))

        project_branch_commit_read = cls(
            branch_id=branch_id,
            created_at=created_at,
            created_by=created_by,
            id=id,
            message=message,
            parent_commit_id=parent_commit_id,
            tree_fingerprint=tree_fingerprint,
            uncommitted_after=uncommitted_after,
        )

        project_branch_commit_read.additional_properties = d
        return project_branch_commit_read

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
