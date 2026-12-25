from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.app_private_dependency import AppPrivateDependency
    from ..models.app_source_finding import AppSourceFinding
    from ..models.app_workspace_update_result_changed_files import AppWorkspaceUpdateResultChangedFiles
    from ..models.app_workspace_update_result_dependencies import AppWorkspaceUpdateResultDependencies
    from ..models.app_workspace_update_result_source_files import AppWorkspaceUpdateResultSourceFiles
    from ..models.writeback_review import WritebackReview


T = TypeVar("T", bound="AppWorkspaceUpdateResult")


@_attrs_define
class AppWorkspaceUpdateResult:
    """The updated workspace plus what this update did to its source files.

    Attributes:
        archived_at (datetime.datetime | None):
        created_at (datetime.datetime):
        created_by (None | UUID):
        dependencies (AppWorkspaceUpdateResultDependencies):
        description (None | str):
        id (UUID):
        name (str):
        project_branch_id (None | UUID):
        project_id (UUID):
        revision (int):
        source_directories (list[str]):
        source_files (AppWorkspaceUpdateResultSourceFiles):
        updated_at (datetime.datetime):
        changed_files (AppWorkspaceUpdateResultChangedFiles | Unset): Source files created or changed by this update,
            with UTF-8 byte size.
        deleted_paths (list[str] | Unset):
        note (None | str | Unset): Set when `unchanged`: why the update wrote nothing.
        private_dependencies (list[AppPrivateDependency] | Unset): Assets this app's source names that are in your My
            files, so only you can open them. Everyone else who opens the app gets a not-found error where it reads them.
            Move them out of My files to share them with the app's audience.
        source_findings (list[AppSourceFinding] | Unset): Every advisory finding for the complete saved source tree
            after this write: the same review Lodge's own app agent receives. Theme findings mean the app departs from
            Lodge's default styling and will not follow the person's light or dark mode. Empty when the source follows Lodge
            conventions.
        source_findings_guidance (None | str | Unset): Set when source_findings is not empty: how to act on them.
        unchanged (bool | Unset): True when this update wrote nothing because everything it asks for is already the
            current state: `revision` is unchanged, changed_files and deleted_paths are empty, and `note` says so. Default:
            False.
        writeback_review (None | Unset | WritebackReview): Per original source, the fields this app edits and whether
            those edits are written back to it. Absent for callers who cannot see source configuration.
        writeback_warnings (list[str] | Unset):
    """

    archived_at: datetime.datetime | None
    created_at: datetime.datetime
    created_by: None | UUID
    dependencies: AppWorkspaceUpdateResultDependencies
    description: None | str
    id: UUID
    name: str
    project_branch_id: None | UUID
    project_id: UUID
    revision: int
    source_directories: list[str]
    source_files: AppWorkspaceUpdateResultSourceFiles
    updated_at: datetime.datetime
    changed_files: AppWorkspaceUpdateResultChangedFiles | Unset = UNSET
    deleted_paths: list[str] | Unset = UNSET
    note: None | str | Unset = UNSET
    private_dependencies: list[AppPrivateDependency] | Unset = UNSET
    source_findings: list[AppSourceFinding] | Unset = UNSET
    source_findings_guidance: None | str | Unset = UNSET
    unchanged: bool | Unset = False
    writeback_review: None | Unset | WritebackReview = UNSET
    writeback_warnings: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.writeback_review import WritebackReview  # noqa: PLC0415

        archived_at: None | str
        if isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        dependencies = self.dependencies.to_dict()

        description: None | str
        description = self.description

        id = str(self.id)

        name = self.name

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        revision = self.revision

        source_directories = self.source_directories

        source_files = self.source_files.to_dict()

        updated_at = self.updated_at.isoformat()

        changed_files: dict[str, Any] | Unset = UNSET
        if not isinstance(self.changed_files, Unset):
            changed_files = self.changed_files.to_dict()

        deleted_paths: list[str] | Unset = UNSET
        if not isinstance(self.deleted_paths, Unset):
            deleted_paths = self.deleted_paths

        note: None | str | Unset
        if isinstance(self.note, Unset):
            note = UNSET
        else:
            note = self.note

        private_dependencies: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.private_dependencies, Unset):
            private_dependencies = []
            for private_dependencies_item_data in self.private_dependencies:
                private_dependencies_item = private_dependencies_item_data.to_dict()
                private_dependencies.append(private_dependencies_item)

        source_findings: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.source_findings, Unset):
            source_findings = []
            for source_findings_item_data in self.source_findings:
                source_findings_item = source_findings_item_data.to_dict()
                source_findings.append(source_findings_item)

        source_findings_guidance: None | str | Unset
        if isinstance(self.source_findings_guidance, Unset):
            source_findings_guidance = UNSET
        else:
            source_findings_guidance = self.source_findings_guidance

        unchanged = self.unchanged

        writeback_review: dict[str, Any] | None | Unset
        if isinstance(self.writeback_review, Unset):
            writeback_review = UNSET
        elif isinstance(self.writeback_review, WritebackReview):
            writeback_review = self.writeback_review.to_dict()
        else:
            writeback_review = self.writeback_review

        writeback_warnings: list[str] | Unset = UNSET
        if not isinstance(self.writeback_warnings, Unset):
            writeback_warnings = self.writeback_warnings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "archived_at": archived_at,
                "created_at": created_at,
                "created_by": created_by,
                "dependencies": dependencies,
                "description": description,
                "id": id,
                "name": name,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "revision": revision,
                "source_directories": source_directories,
                "source_files": source_files,
                "updated_at": updated_at,
            }
        )
        if changed_files is not UNSET:
            field_dict["changed_files"] = changed_files
        if deleted_paths is not UNSET:
            field_dict["deleted_paths"] = deleted_paths
        if note is not UNSET:
            field_dict["note"] = note
        if private_dependencies is not UNSET:
            field_dict["private_dependencies"] = private_dependencies
        if source_findings is not UNSET:
            field_dict["source_findings"] = source_findings
        if source_findings_guidance is not UNSET:
            field_dict["source_findings_guidance"] = source_findings_guidance
        if unchanged is not UNSET:
            field_dict["unchanged"] = unchanged
        if writeback_review is not UNSET:
            field_dict["writeback_review"] = writeback_review
        if writeback_warnings is not UNSET:
            field_dict["writeback_warnings"] = writeback_warnings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_private_dependency import AppPrivateDependency  # noqa: PLC0415
        from ..models.app_source_finding import AppSourceFinding  # noqa: PLC0415
        from ..models.app_workspace_update_result_changed_files import AppWorkspaceUpdateResultChangedFiles  # noqa: PLC0415
        from ..models.app_workspace_update_result_dependencies import AppWorkspaceUpdateResultDependencies  # noqa: PLC0415
        from ..models.app_workspace_update_result_source_files import AppWorkspaceUpdateResultSourceFiles  # noqa: PLC0415
        from ..models.writeback_review import WritebackReview  # noqa: PLC0415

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

        dependencies = AppWorkspaceUpdateResultDependencies.from_dict(d.pop("dependencies"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_project_branch_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id"))

        project_id = UUID(d.pop("project_id"))

        revision = d.pop("revision")

        source_directories = cast(list[str], d.pop("source_directories"))

        source_files = AppWorkspaceUpdateResultSourceFiles.from_dict(d.pop("source_files"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        _changed_files = d.pop("changed_files", UNSET)
        changed_files: AppWorkspaceUpdateResultChangedFiles | Unset
        if isinstance(_changed_files, Unset):
            changed_files = UNSET
        else:
            changed_files = AppWorkspaceUpdateResultChangedFiles.from_dict(_changed_files)

        deleted_paths = cast(list[str], d.pop("deleted_paths", UNSET))

        def _parse_note(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        note = _parse_note(d.pop("note", UNSET))

        _private_dependencies = d.pop("private_dependencies", UNSET)
        private_dependencies: list[AppPrivateDependency] | Unset = UNSET
        if _private_dependencies is not UNSET:
            private_dependencies = []
            for private_dependencies_item_data in _private_dependencies:
                private_dependencies_item = AppPrivateDependency.from_dict(private_dependencies_item_data)

                private_dependencies.append(private_dependencies_item)

        _source_findings = d.pop("source_findings", UNSET)
        source_findings: list[AppSourceFinding] | Unset = UNSET
        if _source_findings is not UNSET:
            source_findings = []
            for source_findings_item_data in _source_findings:
                source_findings_item = AppSourceFinding.from_dict(source_findings_item_data)

                source_findings.append(source_findings_item)

        def _parse_source_findings_guidance(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_findings_guidance = _parse_source_findings_guidance(d.pop("source_findings_guidance", UNSET))

        unchanged = d.pop("unchanged", UNSET)

        def _parse_writeback_review(data: object) -> None | Unset | WritebackReview:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                writeback_review_type_0 = WritebackReview.from_dict(data)

                return writeback_review_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | WritebackReview, data)

        writeback_review = _parse_writeback_review(d.pop("writeback_review", UNSET))

        writeback_warnings = cast(list[str], d.pop("writeback_warnings", UNSET))

        app_workspace_update_result = cls(
            archived_at=archived_at,
            created_at=created_at,
            created_by=created_by,
            dependencies=dependencies,
            description=description,
            id=id,
            name=name,
            project_branch_id=project_branch_id,
            project_id=project_id,
            revision=revision,
            source_directories=source_directories,
            source_files=source_files,
            updated_at=updated_at,
            changed_files=changed_files,
            deleted_paths=deleted_paths,
            note=note,
            private_dependencies=private_dependencies,
            source_findings=source_findings,
            source_findings_guidance=source_findings_guidance,
            unchanged=unchanged,
            writeback_review=writeback_review,
            writeback_warnings=writeback_warnings,
        )

        app_workspace_update_result.additional_properties = d
        return app_workspace_update_result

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
