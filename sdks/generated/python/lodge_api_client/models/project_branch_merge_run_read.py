from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.merge_verification_read import MergeVerificationRead
    from ..models.project_branch_merge_run_read_progress import ProjectBranchMergeRunReadProgress
    from ..models.project_branch_merge_run_read_report import ProjectBranchMergeRunReadReport
    from ..models.run_health import RunHealth


T = TypeVar("T", bound="ProjectBranchMergeRunRead")


@_attrs_define
class ProjectBranchMergeRunRead:
    """
    Attributes:
        action (str):
        branch_id (UUID):
        cancel_requested (bool):
        completed_at (datetime.datetime | None):
        created_at (datetime.datetime):
        error (None | str):
        id (UUID):
        progress (ProjectBranchMergeRunReadProgress):
        project_id (UUID):
        report (ProjectBranchMergeRunReadReport):
        requested_by (None | UUID):
        stage (str):
        started_at (datetime.datetime | None):
        status (str):
        updated_at (datetime.datetime):
        health (None | RunHealth | Unset):
        verification (MergeVerificationRead | None | Unset):
        withheld (bool | Unset):  Default: False.
    """

    action: str
    branch_id: UUID
    cancel_requested: bool
    completed_at: datetime.datetime | None
    created_at: datetime.datetime
    error: None | str
    id: UUID
    progress: ProjectBranchMergeRunReadProgress
    project_id: UUID
    report: ProjectBranchMergeRunReadReport
    requested_by: None | UUID
    stage: str
    started_at: datetime.datetime | None
    status: str
    updated_at: datetime.datetime
    health: None | RunHealth | Unset = UNSET
    verification: MergeVerificationRead | None | Unset = UNSET
    withheld: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.merge_verification_read import MergeVerificationRead  # noqa: PLC0415
        from ..models.run_health import RunHealth  # noqa: PLC0415

        action = self.action

        branch_id = str(self.branch_id)

        cancel_requested = self.cancel_requested

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        created_at = self.created_at.isoformat()

        error: None | str
        error = self.error

        id = str(self.id)

        progress = self.progress.to_dict()

        project_id = str(self.project_id)

        report = self.report.to_dict()

        requested_by: None | str
        if isinstance(self.requested_by, UUID):
            requested_by = str(self.requested_by)
        else:
            requested_by = self.requested_by

        stage = self.stage

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        updated_at = self.updated_at.isoformat()

        health: dict[str, Any] | None | Unset
        if isinstance(self.health, Unset):
            health = UNSET
        elif isinstance(self.health, RunHealth):
            health = self.health.to_dict()
        else:
            health = self.health

        verification: dict[str, Any] | None | Unset
        if isinstance(self.verification, Unset):
            verification = UNSET
        elif isinstance(self.verification, MergeVerificationRead):
            verification = self.verification.to_dict()
        else:
            verification = self.verification

        withheld = self.withheld

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action": action,
                "branch_id": branch_id,
                "cancel_requested": cancel_requested,
                "completed_at": completed_at,
                "created_at": created_at,
                "error": error,
                "id": id,
                "progress": progress,
                "project_id": project_id,
                "report": report,
                "requested_by": requested_by,
                "stage": stage,
                "started_at": started_at,
                "status": status,
                "updated_at": updated_at,
            }
        )
        if health is not UNSET:
            field_dict["health"] = health
        if verification is not UNSET:
            field_dict["verification"] = verification
        if withheld is not UNSET:
            field_dict["withheld"] = withheld

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.merge_verification_read import MergeVerificationRead  # noqa: PLC0415
        from ..models.project_branch_merge_run_read_progress import ProjectBranchMergeRunReadProgress  # noqa: PLC0415
        from ..models.project_branch_merge_run_read_report import ProjectBranchMergeRunReadReport  # noqa: PLC0415
        from ..models.run_health import RunHealth  # noqa: PLC0415

        d = dict(src_dict)
        action = d.pop("action")

        branch_id = UUID(d.pop("branch_id"))

        cancel_requested = d.pop("cancel_requested")

        def _parse_completed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                completed_at_type_0 = datetime.datetime.fromisoformat(data)

                return completed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        completed_at = _parse_completed_at(d.pop("completed_at"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        id = UUID(d.pop("id"))

        progress = ProjectBranchMergeRunReadProgress.from_dict(d.pop("progress"))

        project_id = UUID(d.pop("project_id"))

        report = ProjectBranchMergeRunReadReport.from_dict(d.pop("report"))

        def _parse_requested_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                requested_by_type_0 = UUID(data)

                return requested_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        requested_by = _parse_requested_by(d.pop("requested_by"))

        stage = d.pop("stage")

        def _parse_started_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                started_at_type_0 = datetime.datetime.fromisoformat(data)

                return started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        started_at = _parse_started_at(d.pop("started_at"))

        status = d.pop("status")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_health(data: object) -> None | RunHealth | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                health_type_0 = RunHealth.from_dict(data)

                return health_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | RunHealth | Unset, data)

        health = _parse_health(d.pop("health", UNSET))

        def _parse_verification(data: object) -> MergeVerificationRead | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                verification_type_0 = MergeVerificationRead.from_dict(data)

                return verification_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(MergeVerificationRead | None | Unset, data)

        verification = _parse_verification(d.pop("verification", UNSET))

        withheld = d.pop("withheld", UNSET)

        project_branch_merge_run_read = cls(
            action=action,
            branch_id=branch_id,
            cancel_requested=cancel_requested,
            completed_at=completed_at,
            created_at=created_at,
            error=error,
            id=id,
            progress=progress,
            project_id=project_id,
            report=report,
            requested_by=requested_by,
            stage=stage,
            started_at=started_at,
            status=status,
            updated_at=updated_at,
            health=health,
            verification=verification,
            withheld=withheld,
        )

        project_branch_merge_run_read.additional_properties = d
        return project_branch_merge_run_read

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
