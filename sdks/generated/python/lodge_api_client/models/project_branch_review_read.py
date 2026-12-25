from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.project_branch_change_read import ProjectBranchChangeRead
    from ..models.project_branch_commit_read import ProjectBranchCommitRead
    from ..models.project_branch_leftovers_read import ProjectBranchLeftoversRead
    from ..models.project_branch_merge_run_read import ProjectBranchMergeRunRead
    from ..models.project_branch_review_read_checks_item import ProjectBranchReviewReadChecksItem
    from ..models.project_branch_review_read_foreign_facts_item import ProjectBranchReviewReadForeignFactsItem


T = TypeVar("T", bound="ProjectBranchReviewRead")


@_attrs_define
class ProjectBranchReviewRead:
    """
    Attributes:
        changes (list[ProjectBranchChangeRead]):
        checks (list[ProjectBranchReviewReadChecksItem]):
        commit_id (None | UUID):
        committed_count (int | None):
        modified_count (int | None):
        ready (bool):
        staged_count (int | None):
        untracked_count (int | None):
        changes_truncated (bool | Unset):  Default: False.
        checks_deferred (bool | Unset):  Default: True.
        foreign_facts (list[ProjectBranchReviewReadForeignFactsItem] | Unset):
        has_more (bool | Unset):  Default: False.
        has_staged (bool | None | Unset):
        has_uncommitted (bool | None | Unset):
        hidden_changes (int | None | Unset):  Default: 0.
        latest_commit (None | ProjectBranchCommitRead | Unset):
        latest_run (None | ProjectBranchMergeRunRead | Unset):
        merge_leftovers (None | ProjectBranchLeftoversRead | Unset):
        merged_changes (int | None | Unset):  Default: 0.
        offset (int | Unset):  Default: 0.
        total_changes (int | None | Unset):
        total_is_lower_bound (bool | Unset):  Default: False.
    """

    changes: list[ProjectBranchChangeRead]
    checks: list[ProjectBranchReviewReadChecksItem]
    commit_id: None | UUID
    committed_count: int | None
    modified_count: int | None
    ready: bool
    staged_count: int | None
    untracked_count: int | None
    changes_truncated: bool | Unset = False
    checks_deferred: bool | Unset = True
    foreign_facts: list[ProjectBranchReviewReadForeignFactsItem] | Unset = UNSET
    has_more: bool | Unset = False
    has_staged: bool | None | Unset = UNSET
    has_uncommitted: bool | None | Unset = UNSET
    hidden_changes: int | None | Unset = 0
    latest_commit: None | ProjectBranchCommitRead | Unset = UNSET
    latest_run: None | ProjectBranchMergeRunRead | Unset = UNSET
    merge_leftovers: None | ProjectBranchLeftoversRead | Unset = UNSET
    merged_changes: int | None | Unset = 0
    offset: int | Unset = 0
    total_changes: int | None | Unset = UNSET
    total_is_lower_bound: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.project_branch_commit_read import ProjectBranchCommitRead  # noqa: PLC0415
        from ..models.project_branch_leftovers_read import ProjectBranchLeftoversRead  # noqa: PLC0415
        from ..models.project_branch_merge_run_read import ProjectBranchMergeRunRead  # noqa: PLC0415

        changes = []
        for changes_item_data in self.changes:
            changes_item = changes_item_data.to_dict()
            changes.append(changes_item)

        checks = []
        for checks_item_data in self.checks:
            checks_item = checks_item_data.to_dict()
            checks.append(checks_item)

        commit_id: None | str
        if isinstance(self.commit_id, UUID):
            commit_id = str(self.commit_id)
        else:
            commit_id = self.commit_id

        committed_count: int | None
        committed_count = self.committed_count

        modified_count: int | None
        modified_count = self.modified_count

        ready = self.ready

        staged_count: int | None
        staged_count = self.staged_count

        untracked_count: int | None
        untracked_count = self.untracked_count

        changes_truncated = self.changes_truncated

        checks_deferred = self.checks_deferred

        foreign_facts: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.foreign_facts, Unset):
            foreign_facts = []
            for foreign_facts_item_data in self.foreign_facts:
                foreign_facts_item = foreign_facts_item_data.to_dict()
                foreign_facts.append(foreign_facts_item)

        has_more = self.has_more

        has_staged: bool | None | Unset
        if isinstance(self.has_staged, Unset):
            has_staged = UNSET
        else:
            has_staged = self.has_staged

        has_uncommitted: bool | None | Unset
        if isinstance(self.has_uncommitted, Unset):
            has_uncommitted = UNSET
        else:
            has_uncommitted = self.has_uncommitted

        hidden_changes: int | None | Unset
        if isinstance(self.hidden_changes, Unset):
            hidden_changes = UNSET
        else:
            hidden_changes = self.hidden_changes

        latest_commit: dict[str, Any] | None | Unset
        if isinstance(self.latest_commit, Unset):
            latest_commit = UNSET
        elif isinstance(self.latest_commit, ProjectBranchCommitRead):
            latest_commit = self.latest_commit.to_dict()
        else:
            latest_commit = self.latest_commit

        latest_run: dict[str, Any] | None | Unset
        if isinstance(self.latest_run, Unset):
            latest_run = UNSET
        elif isinstance(self.latest_run, ProjectBranchMergeRunRead):
            latest_run = self.latest_run.to_dict()
        else:
            latest_run = self.latest_run

        merge_leftovers: dict[str, Any] | None | Unset
        if isinstance(self.merge_leftovers, Unset):
            merge_leftovers = UNSET
        elif isinstance(self.merge_leftovers, ProjectBranchLeftoversRead):
            merge_leftovers = self.merge_leftovers.to_dict()
        else:
            merge_leftovers = self.merge_leftovers

        merged_changes: int | None | Unset
        if isinstance(self.merged_changes, Unset):
            merged_changes = UNSET
        else:
            merged_changes = self.merged_changes

        offset = self.offset

        total_changes: int | None | Unset
        if isinstance(self.total_changes, Unset):
            total_changes = UNSET
        else:
            total_changes = self.total_changes

        total_is_lower_bound = self.total_is_lower_bound

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "changes": changes,
                "checks": checks,
                "commit_id": commit_id,
                "committed_count": committed_count,
                "modified_count": modified_count,
                "ready": ready,
                "staged_count": staged_count,
                "untracked_count": untracked_count,
            }
        )
        if changes_truncated is not UNSET:
            field_dict["changes_truncated"] = changes_truncated
        if checks_deferred is not UNSET:
            field_dict["checks_deferred"] = checks_deferred
        if foreign_facts is not UNSET:
            field_dict["foreign_facts"] = foreign_facts
        if has_more is not UNSET:
            field_dict["has_more"] = has_more
        if has_staged is not UNSET:
            field_dict["has_staged"] = has_staged
        if has_uncommitted is not UNSET:
            field_dict["has_uncommitted"] = has_uncommitted
        if hidden_changes is not UNSET:
            field_dict["hidden_changes"] = hidden_changes
        if latest_commit is not UNSET:
            field_dict["latest_commit"] = latest_commit
        if latest_run is not UNSET:
            field_dict["latest_run"] = latest_run
        if merge_leftovers is not UNSET:
            field_dict["merge_leftovers"] = merge_leftovers
        if merged_changes is not UNSET:
            field_dict["merged_changes"] = merged_changes
        if offset is not UNSET:
            field_dict["offset"] = offset
        if total_changes is not UNSET:
            field_dict["total_changes"] = total_changes
        if total_is_lower_bound is not UNSET:
            field_dict["total_is_lower_bound"] = total_is_lower_bound

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.project_branch_change_read import ProjectBranchChangeRead  # noqa: PLC0415
        from ..models.project_branch_commit_read import ProjectBranchCommitRead  # noqa: PLC0415
        from ..models.project_branch_leftovers_read import ProjectBranchLeftoversRead  # noqa: PLC0415
        from ..models.project_branch_merge_run_read import ProjectBranchMergeRunRead  # noqa: PLC0415
        from ..models.project_branch_review_read_checks_item import ProjectBranchReviewReadChecksItem  # noqa: PLC0415
        from ..models.project_branch_review_read_foreign_facts_item import ProjectBranchReviewReadForeignFactsItem  # noqa: PLC0415

        d = dict(src_dict)
        changes = []
        _changes = d.pop("changes")
        for changes_item_data in _changes:
            changes_item = ProjectBranchChangeRead.from_dict(changes_item_data)

            changes.append(changes_item)

        checks = []
        _checks = d.pop("checks")
        for checks_item_data in _checks:
            checks_item = ProjectBranchReviewReadChecksItem.from_dict(checks_item_data)

            checks.append(checks_item)

        def _parse_commit_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                commit_id_type_0 = UUID(data)

                return commit_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        commit_id = _parse_commit_id(d.pop("commit_id"))

        def _parse_committed_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        committed_count = _parse_committed_count(d.pop("committed_count"))

        def _parse_modified_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        modified_count = _parse_modified_count(d.pop("modified_count"))

        ready = d.pop("ready")

        def _parse_staged_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        staged_count = _parse_staged_count(d.pop("staged_count"))

        def _parse_untracked_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        untracked_count = _parse_untracked_count(d.pop("untracked_count"))

        changes_truncated = d.pop("changes_truncated", UNSET)

        checks_deferred = d.pop("checks_deferred", UNSET)

        _foreign_facts = d.pop("foreign_facts", UNSET)
        foreign_facts: list[ProjectBranchReviewReadForeignFactsItem] | Unset = UNSET
        if _foreign_facts is not UNSET:
            foreign_facts = []
            for foreign_facts_item_data in _foreign_facts:
                foreign_facts_item = ProjectBranchReviewReadForeignFactsItem.from_dict(foreign_facts_item_data)

                foreign_facts.append(foreign_facts_item)

        has_more = d.pop("has_more", UNSET)

        def _parse_has_staged(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        has_staged = _parse_has_staged(d.pop("has_staged", UNSET))

        def _parse_has_uncommitted(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        has_uncommitted = _parse_has_uncommitted(d.pop("has_uncommitted", UNSET))

        def _parse_hidden_changes(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        hidden_changes = _parse_hidden_changes(d.pop("hidden_changes", UNSET))

        def _parse_latest_commit(data: object) -> None | ProjectBranchCommitRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                latest_commit_type_0 = ProjectBranchCommitRead.from_dict(data)

                return latest_commit_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectBranchCommitRead | Unset, data)

        latest_commit = _parse_latest_commit(d.pop("latest_commit", UNSET))

        def _parse_latest_run(data: object) -> None | ProjectBranchMergeRunRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                latest_run_type_0 = ProjectBranchMergeRunRead.from_dict(data)

                return latest_run_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectBranchMergeRunRead | Unset, data)

        latest_run = _parse_latest_run(d.pop("latest_run", UNSET))

        def _parse_merge_leftovers(data: object) -> None | ProjectBranchLeftoversRead | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                merge_leftovers_type_0 = ProjectBranchLeftoversRead.from_dict(data)

                return merge_leftovers_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProjectBranchLeftoversRead | Unset, data)

        merge_leftovers = _parse_merge_leftovers(d.pop("merge_leftovers", UNSET))

        def _parse_merged_changes(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        merged_changes = _parse_merged_changes(d.pop("merged_changes", UNSET))

        offset = d.pop("offset", UNSET)

        def _parse_total_changes(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        total_changes = _parse_total_changes(d.pop("total_changes", UNSET))

        total_is_lower_bound = d.pop("total_is_lower_bound", UNSET)

        project_branch_review_read = cls(
            changes=changes,
            checks=checks,
            commit_id=commit_id,
            committed_count=committed_count,
            modified_count=modified_count,
            ready=ready,
            staged_count=staged_count,
            untracked_count=untracked_count,
            changes_truncated=changes_truncated,
            checks_deferred=checks_deferred,
            foreign_facts=foreign_facts,
            has_more=has_more,
            has_staged=has_staged,
            has_uncommitted=has_uncommitted,
            hidden_changes=hidden_changes,
            latest_commit=latest_commit,
            latest_run=latest_run,
            merge_leftovers=merge_leftovers,
            merged_changes=merged_changes,
            offset=offset,
            total_changes=total_changes,
            total_is_lower_bound=total_is_lower_bound,
        )

        project_branch_review_read.additional_properties = d
        return project_branch_review_read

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
