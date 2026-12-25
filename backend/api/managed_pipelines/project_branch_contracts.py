"""API contracts for project branches and their Git-style working trees."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from backend.core.runtime import RunHealth
from backend.modules.project_branches.branch_change_merges import BranchChangeMergeRead
from backend.modules.project_branches.stage_state import StageState, change_state, is_staged


class ProjectBranchCreate(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)


class ProjectBranchTouchedResourceRead(BaseModel):
    resource_kind: str
    resource_id: uuid.UUID
    logical_resource_id: uuid.UUID
    display_name: str
    change_type: str


class ProjectBranchRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    name: str
    description: Optional[str]
    status: str
    created_by: Optional[uuid.UUID] = None
    created_by_name: Optional[str] = None
    proposed_at: Optional[datetime]
    proposed_by: Optional[uuid.UUID]
    merged_at: Optional[datetime]
    merged_by: Optional[uuid.UUID]
    archived_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    last_activity_at: Optional[datetime] = None
    total_changes: int = 0
    uncommitted_changes: int = 0
    commit_count: int = 0
    change_counts: dict[str, int] = Field(default_factory=dict)
    active_run_action: Optional[str] = None
    active_agent_count: int = 0
    touched_resources: list[ProjectBranchTouchedResourceRead] = Field(default_factory=list)
    overlapping_branch_names: list[str] = Field(default_factory=list)


class ProjectBranchSwitchLockRead(BaseModel):
    blocked: bool
    active_run_count: int
    active_goal_count: int
    message: Optional[str] = None


class BranchChangeSourceWritebackRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    property_name: str
    location: Optional[str] = None
    location_url: Optional[str] = None
    connector_type: Optional[str] = None
    read_value: Any = None
    lodge_value: Any = None
    source_value: Any = None
    reason: Optional[str] = None


class ProjectBranchChangeRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    branch_id: uuid.UUID
    resource_kind: str
    resource_id: uuid.UUID
    logical_resource_id: uuid.UUID
    display_name: str
    change_type: str
    state: Literal["untracked", "modified", "deleted", "staged", "committed"]
    staged: bool
    summary: Optional[str]
    before_fingerprint: Optional[str]
    after_fingerprint: Optional[str]
    committed_fingerprint: Optional[str]
    details: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    #: Set on a review page when identity resolution merged this entity away
    #: or merged other records into it.
    merge: Optional[BranchChangeMergeRead] = None
    #: Pending source write-backs held on this branch for this entity until merge.
    source_writebacks: list[BranchChangeSourceWritebackRead] = Field(default_factory=list)


_INTERNAL_DETAIL_KEYS = frozenset(
    {
        "base_snapshot",
        "base_fingerprint",
        "row_fingerprint",
        "source_asset_id",
        "source_asset_kind",
        "from_entity_id",
        "to_entity_id",
    }
)
_HEX_HASH_RE = re.compile(r"^[0-9a-f]{32,}$", re.IGNORECASE)


def public_change_details(details: Mapping[str, Any] | None) -> dict[str, Any]:
    """Strip internal rebase snapshots, hashes, and write-guard plumbing from review payloads."""
    if not details:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in details.items():
        if key in _INTERNAL_DETAIL_KEYS:
            continue
        if key == "source" and value == "branch_write_guard":
            continue
        cleaned[key] = value
    return cleaned


def public_change_display_name(resource_kind: str, display_name: str) -> str:
    """Replace raw internal hash signatures with a readable label."""
    if resource_kind == "network_graph_projection" and _HEX_HASH_RE.match(display_name.strip()):
        return "Network graph cache"
    return display_name


def change_read(
    change: Any,
    stage: StageState,
    *,
    display_name: str | None = None,
) -> ProjectBranchChangeRead:
    """Serialize a ledger row with its effective staged flag, state, and user-safe details."""

    staged = is_staged(change, stage)
    raw_name = display_name if display_name is not None else change.display_name
    derived = {
        "staged": staged,
        "state": change_state(change, staged),
        "merge": None,
        "source_writebacks": [],
        "display_name": public_change_display_name(change.resource_kind, raw_name),
        "details": public_change_details(change.details),
    }
    return ProjectBranchChangeRead.model_validate(
        {
            name: derived[name] if name in derived else getattr(change, name)
            for name in ProjectBranchChangeRead.model_fields
        }
    )


class ProjectBranchChangeUpdate(BaseModel):
    staged: bool


class ProjectBranchChangeStage(BaseModel):
    """Stage or unstage listed changes, or every change matching the review filters."""

    staged: bool
    #: Up to 1,000 changes on this branch. Excludes ``all_matching``.
    change_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=1000)
    #: Every change matching ``state``, ``kind`` and ``search``, as the review
    #: lists them, whose current version is not committed yet. Without a
    #: filter or ``limit`` this is one branch write.
    all_matching: bool = False
    state: Literal["untracked", "modified", "deleted", "staged", "committed"] | None = None
    kind: str | None = Field(default=None, max_length=64)
    search: str | None = Field(default=None, max_length=256)
    #: With ``all_matching``: flip at most this many, in review order. A commit
    #: takes every staged change whatever its size, and a merge refuses while any
    #: change is uncommitted, so a partial stage never splits what reaches Main.
    limit: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _one_selection(self) -> ProjectBranchChangeStage:
        if (self.change_ids is None) == (not self.all_matching):
            raise ValueError("send change_ids or all_matching=true, not both")
        filtered = self.state or self.kind or self.search or self.limit is not None
        if self.change_ids is not None and filtered:
            raise ValueError("state, kind, search and limit apply only with all_matching")
        return self


class ProjectBranchStageSkip(BaseModel):
    id: uuid.UUID
    display_name: str
    reason: Literal["no current version"] = "no current version"


class ProjectBranchStageRead(BaseModel):
    staged: bool
    #: Changes whose staged state changed; already staged (or unstaged) ones are not counted.
    applied: int
    #: Selected changes with no current version, which cannot be staged.
    skipped: list[ProjectBranchStageSkip]
    #: Skipped changes whose records the caller cannot open, counted, not named.
    hidden_skipped: int = 0


class ProjectBranchCommitCreate(BaseModel):
    message: str = Field(min_length=1, max_length=512)


class ProjectBranchCommitRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    branch_id: uuid.UUID
    parent_commit_id: Optional[uuid.UUID]
    message: str
    tree_fingerprint: str
    created_by: Optional[uuid.UUID]
    created_at: datetime
    #: A new commit only: changes still uncommitted after it, like ``git status``
    #: (a change edited after staging is one). A merge refuses until this is 0.
    uncommitted_after: Optional[int] = None


class MergeVerificationRead(BaseModel):
    """What the post-merge verification found (``report["verification"]``).

    ``status`` is ``verified`` (the sampled Main views equal the branch's),
    ``differences`` (they do not, or Main holds dangling references; the merge
    stands and an operator acts), ``error`` or ``interrupted`` (the
    verification did not finish; the merge stands unverified) or ``pending``.
    """

    status: str
    checked_at: Optional[str] = None
    complete: Optional[bool] = None
    sampled_entities: int = 0
    compared_entities: int = 0
    difference_count: int = 0
    differences: list[str] = Field(default_factory=list)
    reference_problems: list[str] = Field(default_factory=list)
    #: Rows the merge left aside (not committed or not merged); the branch
    #: view included them, so they may explain differences.
    residual_rows: int = 0
    error: Optional[str] = None

    @classmethod
    def from_report(cls, report: dict[str, Any]) -> "MergeVerificationRead | None":
        raw = report.get("verification")
        if not isinstance(raw, dict) or not raw.get("status"):
            return None
        sample: dict[str, Any] = raw.get("sample") or {}
        references: dict[str, Any] = raw.get("references") or {}
        return cls(
            status=str(raw["status"]),
            checked_at=raw.get("checked_at"),
            complete=raw.get("complete"),
            sampled_entities=int(sample.get("entities") or 0),
            compared_entities=int(sample.get("compared") or 0),
            difference_count=int(raw.get("difference_count") or 0),
            differences=[str(line) for line in raw.get("differences") or []],
            reference_problems=[str(line) for line in references.get("problems") or []],
            residual_rows=int(raw.get("residual_rows") or 0),
            error=raw.get("error"),
        )


class ProjectBranchMergeRunRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    branch_id: uuid.UUID
    action: str
    status: str
    stage: str
    progress: dict[str, Any]
    report: dict[str, Any]
    error: Optional[str]
    cancel_requested: bool
    requested_by: Optional[uuid.UUID]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    #: The lifecycle half of the run, on the one shared implementation.
    #: Without it neither the UI nor the agent could tell a lease renewed
    #: three seconds ago from one dead for nine minutes, and "no progress for
    #: 12m, deadline in 48m" rendered as a spinner. Optional so that a row
    #: written before this shipped still serializes.
    health: Optional[RunHealth] = None
    #: A merge's post-merge verification, from ``report["verification"]``.
    verification: Optional[MergeVerificationRead] = None
    #: True when ``report``, ``error`` and ``verification`` are withheld because
    #: they may name records the caller cannot open.
    withheld: bool = False

    @model_validator(mode="after")
    def _verification_from_report(self) -> "ProjectBranchMergeRunRead":
        if self.verification is None:
            self.verification = MergeVerificationRead.from_report(self.report or {})
        return self


class ProjectBranchLeftoversRead(BaseModel):
    """Uncommitted changes a merge left out of Main, like ``git status`` after it."""

    changes: int
    examples: list[str] = Field(default_factory=list)
    #: The branch they were recovered as; None while they wait to be recovered.
    recovered_branch_id: Optional[uuid.UUID] = None


class ProjectBranchReviewRead(BaseModel):
    ready: bool
    commit_id: Optional[uuid.UUID]
    committed_count: int | None
    staged_count: int | None
    untracked_count: int | None
    modified_count: int | None
    checks: list[dict[str, Any]]
    changes: list[ProjectBranchChangeRead]
    # The list above is one page; these say whether and how much is beyond it,
    # so a huge branch is stated rather than silently clipped.
    total_changes: int | None = None
    # True when total_changes is the display cap, not the real size — the
    # pane renders "N+" instead of presenting the cap as a fact.
    total_is_lower_bound: bool = False
    changes_truncated: bool = False
    #: Changes on this page whose records the caller cannot open, shown only as
    #: this count. None while a name search is active: a count of hidden
    #: matches would reveal what hidden records are called.
    hidden_changes: int | None = 0
    latest_commit: Optional[ProjectBranchCommitRead] = None
    latest_run: Optional[ProjectBranchMergeRunRead] = None
    has_staged: bool | None = None
    has_uncommitted: bool | None = None
    checks_deferred: bool = True
    # Fact tables in which this branch wrote facts on existing Main rows
    # without copying them, and how a merge promotes them (not counted here).
    foreign_facts: list[dict[str, Any]] = Field(default_factory=list)
    offset: int = 0
    has_more: bool = False
    #: Changes in this view whose entity identity resolution merged into
    #: another record, across every page. None when the count timed out.
    merged_changes: int | None = 0
    #: A merged branch only: what its merge left out, and whether it was recovered.
    merge_leftovers: Optional[ProjectBranchLeftoversRead] = None


class ProjectBranchRunCreate(BaseModel):
    action: Literal["merge", "delete", "stage", "unstage", "commit", "revert", "rebase"] = "merge"
    confirm_committed: bool = False
    message: str | None = Field(default=None, min_length=1, max_length=512)
    change_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=20_000)
    expected_commit_id: uuid.UUID | None = None
    resolutions: dict[uuid.UUID, dict[str, str]] | None = Field(default=None, max_length=20_000)
    #: Merge only the commit and leave exactly this many uncommitted changes on
    #: the branch, where they stay recoverable. Required while any change is
    #: uncommitted; a different count is refused.
    leave_uncommitted: int | None = Field(default=None, ge=1)
    #: The merge deprecates or deletes an entity type that other projects use,
    #: and the caller has seen the list of those dependents. Without it such a
    #: merge is refused and the refusal lists them.
    acknowledge_dependents: bool = False
    #: The branch creates relationship or operation types that structurally
    #: overlap existing Main definitions, and the caller explicitly chose to
    #: merge them anyway instead of reconciling on the branch.
    acknowledge_overlaps: bool = False


class ProjectBranchMergeCreate(BaseModel):
    """Merge the branch's latest commit into Main, as Check & merge does."""

    #: The commit the caller reviewed. When set, the merge is refused unless it
    #: is still the branch's latest commit, so work committed after the review
    #: is never merged unseen.
    expected_commit_id: uuid.UUID | None = None
    #: Merge only the commit and leave exactly this many uncommitted changes on
    #: the branch, where they stay recoverable. Required while any change is
    #: uncommitted; a different count is refused.
    leave_uncommitted: int | None = Field(default=None, ge=1)
    #: The merge deprecates or deletes an entity type that other projects use,
    #: and the caller has seen the list of those dependents. Without it such a
    #: merge is refused and the refusal lists them.
    acknowledge_dependents: bool = False
    #: The branch creates relationship or operation types that structurally
    #: overlap existing Main definitions, and the caller explicitly chose to
    #: merge them anyway instead of reconciling on the branch.
    acknowledge_overlaps: bool = False
