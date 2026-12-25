from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.project_branch_change_read_state import ProjectBranchChangeReadState
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.branch_change_merge_read import BranchChangeMergeRead
    from ..models.branch_change_source_writeback_read import BranchChangeSourceWritebackRead
    from ..models.project_branch_change_read_details import ProjectBranchChangeReadDetails


T = TypeVar("T", bound="ProjectBranchChangeRead")


@_attrs_define
class ProjectBranchChangeRead:
    """
    Attributes:
        after_fingerprint (None | str):
        before_fingerprint (None | str):
        branch_id (UUID):
        change_type (str):
        committed_fingerprint (None | str):
        created_at (datetime.datetime):
        details (ProjectBranchChangeReadDetails):
        display_name (str):
        id (UUID):
        logical_resource_id (UUID):
        resource_id (UUID):
        resource_kind (str):
        staged (bool):
        state (ProjectBranchChangeReadState):
        summary (None | str):
        updated_at (datetime.datetime):
        merge (BranchChangeMergeRead | None | Unset):
        source_writebacks (list[BranchChangeSourceWritebackRead] | Unset):
    """

    after_fingerprint: None | str
    before_fingerprint: None | str
    branch_id: UUID
    change_type: str
    committed_fingerprint: None | str
    created_at: datetime.datetime
    details: ProjectBranchChangeReadDetails
    display_name: str
    id: UUID
    logical_resource_id: UUID
    resource_id: UUID
    resource_kind: str
    staged: bool
    state: ProjectBranchChangeReadState
    summary: None | str
    updated_at: datetime.datetime
    merge: BranchChangeMergeRead | None | Unset = UNSET
    source_writebacks: list[BranchChangeSourceWritebackRead] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.branch_change_merge_read import BranchChangeMergeRead  # noqa: PLC0415

        after_fingerprint: None | str
        after_fingerprint = self.after_fingerprint

        before_fingerprint: None | str
        before_fingerprint = self.before_fingerprint

        branch_id = str(self.branch_id)

        change_type = self.change_type

        committed_fingerprint: None | str
        committed_fingerprint = self.committed_fingerprint

        created_at = self.created_at.isoformat()

        details = self.details.to_dict()

        display_name = self.display_name

        id = str(self.id)

        logical_resource_id = str(self.logical_resource_id)

        resource_id = str(self.resource_id)

        resource_kind = self.resource_kind

        staged = self.staged

        state = self.state.value

        summary: None | str
        summary = self.summary

        updated_at = self.updated_at.isoformat()

        merge: dict[str, Any] | None | Unset
        if isinstance(self.merge, Unset):
            merge = UNSET
        elif isinstance(self.merge, BranchChangeMergeRead):
            merge = self.merge.to_dict()
        else:
            merge = self.merge

        source_writebacks: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.source_writebacks, Unset):
            source_writebacks = []
            for source_writebacks_item_data in self.source_writebacks:
                source_writebacks_item = source_writebacks_item_data.to_dict()
                source_writebacks.append(source_writebacks_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "after_fingerprint": after_fingerprint,
                "before_fingerprint": before_fingerprint,
                "branch_id": branch_id,
                "change_type": change_type,
                "committed_fingerprint": committed_fingerprint,
                "created_at": created_at,
                "details": details,
                "display_name": display_name,
                "id": id,
                "logical_resource_id": logical_resource_id,
                "resource_id": resource_id,
                "resource_kind": resource_kind,
                "staged": staged,
                "state": state,
                "summary": summary,
                "updated_at": updated_at,
            }
        )
        if merge is not UNSET:
            field_dict["merge"] = merge
        if source_writebacks is not UNSET:
            field_dict["source_writebacks"] = source_writebacks

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.branch_change_merge_read import BranchChangeMergeRead  # noqa: PLC0415
        from ..models.branch_change_source_writeback_read import BranchChangeSourceWritebackRead  # noqa: PLC0415
        from ..models.project_branch_change_read_details import ProjectBranchChangeReadDetails  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_after_fingerprint(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        after_fingerprint = _parse_after_fingerprint(d.pop("after_fingerprint"))

        def _parse_before_fingerprint(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        before_fingerprint = _parse_before_fingerprint(d.pop("before_fingerprint"))

        branch_id = UUID(d.pop("branch_id"))

        change_type = d.pop("change_type")

        def _parse_committed_fingerprint(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        committed_fingerprint = _parse_committed_fingerprint(d.pop("committed_fingerprint"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        details = ProjectBranchChangeReadDetails.from_dict(d.pop("details"))

        display_name = d.pop("display_name")

        id = UUID(d.pop("id"))

        logical_resource_id = UUID(d.pop("logical_resource_id"))

        resource_id = UUID(d.pop("resource_id"))

        resource_kind = d.pop("resource_kind")

        staged = d.pop("staged")

        state = ProjectBranchChangeReadState(d.pop("state"))

        def _parse_summary(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        summary = _parse_summary(d.pop("summary"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_merge(data: object) -> BranchChangeMergeRead | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                merge_type_0 = BranchChangeMergeRead.from_dict(data)

                return merge_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(BranchChangeMergeRead | None | Unset, data)

        merge = _parse_merge(d.pop("merge", UNSET))

        _source_writebacks = d.pop("source_writebacks", UNSET)
        source_writebacks: list[BranchChangeSourceWritebackRead] | Unset = UNSET
        if _source_writebacks is not UNSET:
            source_writebacks = []
            for source_writebacks_item_data in _source_writebacks:
                source_writebacks_item = BranchChangeSourceWritebackRead.from_dict(source_writebacks_item_data)

                source_writebacks.append(source_writebacks_item)

        project_branch_change_read = cls(
            after_fingerprint=after_fingerprint,
            before_fingerprint=before_fingerprint,
            branch_id=branch_id,
            change_type=change_type,
            committed_fingerprint=committed_fingerprint,
            created_at=created_at,
            details=details,
            display_name=display_name,
            id=id,
            logical_resource_id=logical_resource_id,
            resource_id=resource_id,
            resource_kind=resource_kind,
            staged=staged,
            state=state,
            summary=summary,
            updated_at=updated_at,
            merge=merge,
            source_writebacks=source_writebacks,
        )

        project_branch_change_read.additional_properties = d
        return project_branch_change_read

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
