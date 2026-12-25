from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.project_branch_read_change_counts import ProjectBranchReadChangeCounts
    from ..models.project_branch_touched_resource_read import ProjectBranchTouchedResourceRead


T = TypeVar("T", bound="ProjectBranchRead")


@_attrs_define
class ProjectBranchRead:
    """
    Attributes:
        archived_at (datetime.datetime | None):
        created_at (datetime.datetime):
        description (None | str):
        id (UUID):
        merged_at (datetime.datetime | None):
        merged_by (None | UUID):
        name (str):
        project_id (UUID):
        proposed_at (datetime.datetime | None):
        proposed_by (None | UUID):
        status (str):
        tenant_id (None | UUID):
        updated_at (datetime.datetime):
        active_agent_count (int | Unset):  Default: 0.
        active_run_action (None | str | Unset):
        change_counts (ProjectBranchReadChangeCounts | Unset):
        commit_count (int | Unset):  Default: 0.
        created_by (None | Unset | UUID):
        created_by_name (None | str | Unset):
        last_activity_at (datetime.datetime | None | Unset):
        overlapping_branch_names (list[str] | Unset):
        total_changes (int | Unset):  Default: 0.
        touched_resources (list[ProjectBranchTouchedResourceRead] | Unset):
        uncommitted_changes (int | Unset):  Default: 0.
    """

    archived_at: datetime.datetime | None
    created_at: datetime.datetime
    description: None | str
    id: UUID
    merged_at: datetime.datetime | None
    merged_by: None | UUID
    name: str
    project_id: UUID
    proposed_at: datetime.datetime | None
    proposed_by: None | UUID
    status: str
    tenant_id: None | UUID
    updated_at: datetime.datetime
    active_agent_count: int | Unset = 0
    active_run_action: None | str | Unset = UNSET
    change_counts: ProjectBranchReadChangeCounts | Unset = UNSET
    commit_count: int | Unset = 0
    created_by: None | Unset | UUID = UNSET
    created_by_name: None | str | Unset = UNSET
    last_activity_at: datetime.datetime | None | Unset = UNSET
    overlapping_branch_names: list[str] | Unset = UNSET
    total_changes: int | Unset = 0
    touched_resources: list[ProjectBranchTouchedResourceRead] | Unset = UNSET
    uncommitted_changes: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        archived_at: None | str
        if isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        created_at = self.created_at.isoformat()

        description: None | str
        description = self.description

        id = str(self.id)

        merged_at: None | str
        if isinstance(self.merged_at, datetime.datetime):
            merged_at = self.merged_at.isoformat()
        else:
            merged_at = self.merged_at

        merged_by: None | str
        if isinstance(self.merged_by, UUID):
            merged_by = str(self.merged_by)
        else:
            merged_by = self.merged_by

        name = self.name

        project_id = str(self.project_id)

        proposed_at: None | str
        if isinstance(self.proposed_at, datetime.datetime):
            proposed_at = self.proposed_at.isoformat()
        else:
            proposed_at = self.proposed_at

        proposed_by: None | str
        if isinstance(self.proposed_by, UUID):
            proposed_by = str(self.proposed_by)
        else:
            proposed_by = self.proposed_by

        status = self.status

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        active_agent_count = self.active_agent_count

        active_run_action: None | str | Unset
        if isinstance(self.active_run_action, Unset):
            active_run_action = UNSET
        else:
            active_run_action = self.active_run_action

        change_counts: dict[str, Any] | Unset = UNSET
        if not isinstance(self.change_counts, Unset):
            change_counts = self.change_counts.to_dict()

        commit_count = self.commit_count

        created_by: None | str | Unset
        if isinstance(self.created_by, Unset):
            created_by = UNSET
        elif isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        created_by_name: None | str | Unset
        if isinstance(self.created_by_name, Unset):
            created_by_name = UNSET
        else:
            created_by_name = self.created_by_name

        last_activity_at: None | str | Unset
        if isinstance(self.last_activity_at, Unset):
            last_activity_at = UNSET
        elif isinstance(self.last_activity_at, datetime.datetime):
            last_activity_at = self.last_activity_at.isoformat()
        else:
            last_activity_at = self.last_activity_at

        overlapping_branch_names: list[str] | Unset = UNSET
        if not isinstance(self.overlapping_branch_names, Unset):
            overlapping_branch_names = self.overlapping_branch_names

        total_changes = self.total_changes

        touched_resources: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.touched_resources, Unset):
            touched_resources = []
            for touched_resources_item_data in self.touched_resources:
                touched_resources_item = touched_resources_item_data.to_dict()
                touched_resources.append(touched_resources_item)

        uncommitted_changes = self.uncommitted_changes

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "archived_at": archived_at,
                "created_at": created_at,
                "description": description,
                "id": id,
                "merged_at": merged_at,
                "merged_by": merged_by,
                "name": name,
                "project_id": project_id,
                "proposed_at": proposed_at,
                "proposed_by": proposed_by,
                "status": status,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
            }
        )
        if active_agent_count is not UNSET:
            field_dict["active_agent_count"] = active_agent_count
        if active_run_action is not UNSET:
            field_dict["active_run_action"] = active_run_action
        if change_counts is not UNSET:
            field_dict["change_counts"] = change_counts
        if commit_count is not UNSET:
            field_dict["commit_count"] = commit_count
        if created_by is not UNSET:
            field_dict["created_by"] = created_by
        if created_by_name is not UNSET:
            field_dict["created_by_name"] = created_by_name
        if last_activity_at is not UNSET:
            field_dict["last_activity_at"] = last_activity_at
        if overlapping_branch_names is not UNSET:
            field_dict["overlapping_branch_names"] = overlapping_branch_names
        if total_changes is not UNSET:
            field_dict["total_changes"] = total_changes
        if touched_resources is not UNSET:
            field_dict["touched_resources"] = touched_resources
        if uncommitted_changes is not UNSET:
            field_dict["uncommitted_changes"] = uncommitted_changes

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.project_branch_read_change_counts import ProjectBranchReadChangeCounts  # noqa: PLC0415
        from ..models.project_branch_touched_resource_read import ProjectBranchTouchedResourceRead  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_archived_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        archived_at = _parse_archived_at(d.pop("archived_at"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        def _parse_merged_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                merged_at_type_0 = datetime.datetime.fromisoformat(data)

                return merged_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        merged_at = _parse_merged_at(d.pop("merged_at"))

        def _parse_merged_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                merged_by_type_0 = UUID(data)

                return merged_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        merged_by = _parse_merged_by(d.pop("merged_by"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        def _parse_proposed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                proposed_at_type_0 = datetime.datetime.fromisoformat(data)

                return proposed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        proposed_at = _parse_proposed_at(d.pop("proposed_at"))

        def _parse_proposed_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                proposed_by_type_0 = UUID(data)

                return proposed_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        proposed_by = _parse_proposed_by(d.pop("proposed_by"))

        status = d.pop("status")

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        active_agent_count = d.pop("active_agent_count", UNSET)

        def _parse_active_run_action(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        active_run_action = _parse_active_run_action(d.pop("active_run_action", UNSET))

        _change_counts = d.pop("change_counts", UNSET)
        change_counts: ProjectBranchReadChangeCounts | Unset
        if isinstance(_change_counts, Unset):
            change_counts = UNSET
        else:
            change_counts = ProjectBranchReadChangeCounts.from_dict(_change_counts)

        commit_count = d.pop("commit_count", UNSET)

        def _parse_created_by(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        created_by = _parse_created_by(d.pop("created_by", UNSET))

        def _parse_created_by_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        created_by_name = _parse_created_by_name(d.pop("created_by_name", UNSET))

        def _parse_last_activity_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_activity_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_activity_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_activity_at = _parse_last_activity_at(d.pop("last_activity_at", UNSET))

        overlapping_branch_names = cast(list[str], d.pop("overlapping_branch_names", UNSET))

        total_changes = d.pop("total_changes", UNSET)

        _touched_resources = d.pop("touched_resources", UNSET)
        touched_resources: list[ProjectBranchTouchedResourceRead] | Unset = UNSET
        if _touched_resources is not UNSET:
            touched_resources = []
            for touched_resources_item_data in _touched_resources:
                touched_resources_item = ProjectBranchTouchedResourceRead.from_dict(touched_resources_item_data)

                touched_resources.append(touched_resources_item)

        uncommitted_changes = d.pop("uncommitted_changes", UNSET)

        project_branch_read = cls(
            archived_at=archived_at,
            created_at=created_at,
            description=description,
            id=id,
            merged_at=merged_at,
            merged_by=merged_by,
            name=name,
            project_id=project_id,
            proposed_at=proposed_at,
            proposed_by=proposed_by,
            status=status,
            tenant_id=tenant_id,
            updated_at=updated_at,
            active_agent_count=active_agent_count,
            active_run_action=active_run_action,
            change_counts=change_counts,
            commit_count=commit_count,
            created_by=created_by,
            created_by_name=created_by_name,
            last_activity_at=last_activity_at,
            overlapping_branch_names=overlapping_branch_names,
            total_changes=total_changes,
            touched_resources=touched_resources,
            uncommitted_changes=uncommitted_changes,
        )

        project_branch_read.additional_properties = d
        return project_branch_read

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
