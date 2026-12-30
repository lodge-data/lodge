"""Project-owned React application workspace."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Optional

from pydantic import field_validator, model_validator
from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)
from backend.models.tables.source_writeback_review import WritebackReview
from backend.models.workspaces.app_contracts import (
    APPLY_PATCH_EXAMPLE,
    UNIFIED_DIFF_EXAMPLE,
    validate_dependencies,
    validate_source_directories,
    validate_source_entries,
    validate_source_files,
)
from backend.modules.app_workspaces.embedded_data_guard import check_changed_embedded_data


class AppWorkspace(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "app_workspaces"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    name: str = Field(max_length=512, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    source_files: dict[str, str] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    source_directories: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    dependencies: dict[str, str] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    revision: int = Field(default=1, ge=1)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )


class AppWorkspaceCreate(SQLModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    source_files: Optional[dict[str, str]] = None
    source_directories: Optional[list[str]] = None
    dependencies: Optional[dict[str, str]] = None

    @field_validator("source_files")
    @classmethod
    def _source_files(cls, value: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
        if value is None:
            return None
        validated = validate_source_files(value)
        check_changed_embedded_data(None, validated)
        return validated

    @field_validator("source_directories")
    @classmethod
    def _source_directories(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return validate_source_directories(value) if value is not None else None

    @field_validator("dependencies")
    @classmethod
    def _dependencies(cls, value: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
        return validate_dependencies(value) if value is not None else None

    @model_validator(mode="after")
    def _dependencies_from_package_json(self) -> "AppWorkspaceCreate":
        """Without explicit dependencies, the app's package.json declares them, as on update."""
        package = (self.source_files or {}).get("package.json")
        if self.dependencies is None and package is not None:
            try:
                declared = json.loads(package).get("dependencies")
            except (json.JSONDecodeError, AttributeError) as exc:
                raise ValueError("package.json must be a JSON object") from exc
            if not isinstance(declared, dict):
                raise ValueError("package.json dependencies must be an object")
            self.dependencies = validate_dependencies(declared)
        return self


class AppWorkspaceUpdate(SQLModel):
    """Change an app workspace by sending only what changes.

    ``patch`` (a standard unified diff, or the apply_patch envelope) edits
    existing files, ``files_upsert`` creates or rewrites whole files,
    ``directories_upsert`` adds empty directories and ``delete_paths`` removes
    files or directories. They apply in the order deletes, upserts, patch
    against the current tree, so every file you do not name stays
    byte-for-byte. Never resend unchanged files. The update is atomic and
    guarded by ``expected_revision``: 409 names the current revision when it is
    stale, and 422 writes nothing when a patch or path is bad.

    ``source_files`` on its own is another spelling of ``files_upsert``. Only
    with ``replace_source_files: true`` is it a whole-tree replacement, for the
    rare deliberate rewrite; that mode cannot be combined with the changed-files
    fields.
    """

    # Which field combinations are accepted is checked in
    # ``source_changes.resolve_update_sources``, where the current tree is known
    # and every refusal gains the accepted patch formats.

    expected_revision: Optional[int] = Field(
        default=None,
        ge=1,
        description=(
            "The revision you last read (the workspace's `revision`). Required when source "
            "changes. A stale value returns 409 whose detail names the current revision: "
            "re-read, reconcile, and retry."
        ),
    )
    name: Optional[str] = Field(
        default=None, min_length=1, max_length=512, description="New workspace name."
    )
    description: Optional[str] = Field(
        default=None, max_length=4096, description="New workspace description."
    )
    patch: Optional[str] = Field(
        default=None,
        description=(
            "Changed lines of existing files. Default format: a standard unified diff "
            "(`git diff` or `diff -u` output; a/ and b/ prefixes optional; `--- /dev/null` "
            "adds a file and `+++ /dev/null` deletes one), for example:\n"
            f"{UNIFIED_DIFF_EXAMPLE}\n"
            "Also accepted: the apply_patch envelope, for example:\n"
            f"{APPLY_PATCH_EXAMPLE}\n"
            "Hunks are located by their context lines, so copy them from the current file; "
            "header line numbers only choose between identical matches. Applied after "
            "delete_paths and files_upsert. A hunk that does not apply returns 422 and "
            "nothing is written."
        ),
    )
    files_upsert: Optional[dict[str, str]] = Field(
        default=None,
        description=(
            "Whole contents of only the files to create or rewrite, keyed by path. Never "
            "resend unchanged files: every file not named here stays byte-for-byte. Prefer "
            "patch for a small edit to a large file. source_files without "
            "replace_source_files is the same upsert."
        ),
    )
    directories_upsert: Optional[list[str]] = Field(
        default=None,
        description="Empty directories to create. Files create their parent directories.",
    )
    delete_paths: Optional[list[str]] = Field(
        default=None,
        description=(
            "Files or directories to remove. Each must exist. Applied before files_upsert "
            "and patch."
        ),
    )
    source_files: Optional[dict[str, str]] = Field(
        default=None,
        description=(
            "Without replace_source_files: the same as files_upsert, whole contents of only "
            "the files to create or rewrite, and every file not named stays byte-for-byte "
            "(send one of source_files or files_upsert, not both). With "
            "replace_source_files: true: the complete new source tree, which must include "
            "src/main.tsx; every existing file it omits is deleted and listed in "
            "deleted_paths."
        ),
    )
    replace_source_files: bool = Field(
        default=False,
        description=(
            "Makes source_files a whole-tree replacement that deletes every existing file it "
            "omits. Only for a deliberate rewrite of the whole app; cannot be combined with "
            "patch, files_upsert, directories_upsert, delete_paths or source_directories."
        ),
    )
    restore_older_files: bool = Field(
        default=False,
        description=(
            "Allows a whole file you send to be an earlier version of itself. Without it, a "
            "save that puts back an older copy returns 409 naming the files, because it "
            "undoes the edits made since. Set it only when undoing them is what was asked."
        ),
    )
    source_directories: Optional[list[str]] = Field(
        default=None,
        description=(
            "The complete list of empty directories, sent on its own. With changed-files "
            "edits use directories_upsert instead."
        ),
    )
    dependencies: Optional[dict[str, str]] = Field(
        default=None,
        description=(
            "npm dependencies (package name to exact version), sent on its own or with "
            "source_files. Changed-files edits derive dependencies from package.json, so "
            "change package.json in patch or files_upsert instead."
        ),
    )

    @field_validator("source_files")
    @classmethod
    def _source_files(cls, value: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
        # Entries only: an upsert names a few files, so the entry-point rule
        # applies to the resulting tree, checked once the tree is known.
        return validate_source_entries(value) if value is not None else None

    @field_validator("source_directories")
    @classmethod
    def _source_directories(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return validate_source_directories(value) if value is not None else None

    @field_validator("dependencies")
    @classmethod
    def _dependencies(cls, value: Optional[dict[str, str]]) -> Optional[dict[str, str]]:
        return validate_dependencies(value) if value is not None else None


class AppPrivateDependency(SQLModel):
    """An asset the app's source names that sits in the caller's own My files."""

    asset_kind: str = Field(description="Library kind of the asset, for example datatable.")
    asset_id: uuid.UUID
    name: Optional[str] = Field(default=None, description="The asset's display name.")


class AppWorkspaceRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID]
    name: str
    description: Optional[str]
    source_files: dict[str, str]
    source_directories: list[str]
    dependencies: dict[str, str]
    revision: int
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]
    writeback_warnings: list[str] = Field(default_factory=list)
    writeback_review: Optional[WritebackReview] = Field(
        default=None,
        description=(
            "Per original source, the fields this app edits and whether those edits are "
            "written back to it. Absent for callers who cannot see source configuration."
        ),
    )
    private_dependencies: list[AppPrivateDependency] = Field(
        default_factory=list,
        description=(
            "Assets this app's source names that are in your My files, so only you can "
            "open them. Everyone else who opens the app gets a not-found error where it "
            "reads them. Move them out of My files to share them with the app's audience."
        ),
    )


class AppSourceFinding(SQLModel):
    """One advisory observation about an app's saved source tree."""

    kind: str = Field(
        description=(
            "What was found, for example lodge_theme_overridden, fixed_palette_color, "
            "custom_font_family, custom_gradient, fixed_tailwind_palette, or a "
            "project-structure problem."
        )
    )
    path: str = Field(description="The source file the finding is about.")
    message: str = Field(description="What is wrong and what to use instead.")


class AppWorkspaceWriteResult(AppWorkspaceRead):
    """A saved workspace plus Lodge's advisory review of its whole source tree."""

    source_findings: list[AppSourceFinding] = Field(
        default_factory=list,
        description=(
            "Every advisory finding for the complete saved source tree after this write: "
            "the same review Lodge's own app agent receives. Theme findings mean the app "
            "departs from Lodge's default styling and will not follow the person's light "
            "or dark mode. Empty when the source follows Lodge conventions."
        ),
    )
    source_findings_guidance: Optional[str] = Field(
        default=None,
        description="Set when source_findings is not empty: how to act on them.",
    )


class AppWorkspaceUpdateResult(AppWorkspaceWriteResult):
    """The updated workspace plus what this update did to its source files."""

    changed_files: dict[str, int] = Field(
        default_factory=dict,
        description="Source files created or changed by this update, with UTF-8 byte size.",
    )
    deleted_paths: list[str] = Field(default_factory=list)
    unchanged: bool = Field(
        default=False,
        description=(
            "True when this update wrote nothing because everything it asks for is already "
            "the current state: `revision` is unchanged, changed_files and deleted_paths "
            "are empty, and `note` says so."
        ),
    )
    note: Optional[str] = Field(
        default=None, description="Set when `unchanged`: why the update wrote nothing."
    )

    @model_validator(mode="after")
    def _explain_unchanged(self) -> "AppWorkspaceUpdateResult":
        if self.unchanged and self.note is None:
            self.note = (
                "This update changed nothing: what it asks for is already the current state "
                "(the files it names already have exactly that content), so nothing was "
                f"written and revision stays {self.revision}. If you expected a change, "
                f"re-read the file (GET /api/app-workspaces/{self.id}/files?path=...) "
                "and build the edit from its current text."
            )
        return self


class AppWorkspaceFileRead(SQLModel):
    workspace_id: uuid.UUID
    revision: int
    path: str
    content: str


class AppWorkspaceSummary(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID]
    name: str
    description: Optional[str]
    revision: int
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]


__all__ = [
    "AppSourceFinding",
    "AppWorkspace",
    "AppWorkspaceCreate",
    "AppWorkspaceDiagnosticsReport",
    "AppWorkspaceFetchRequest",
    "AppWorkspaceFileRead",
    "AppWorkspaceUpdateResult",
    "AppWorkspaceFetchResponse",
    "AppPrivateDependency",
    "AppWorkspaceRead",
    "AppWorkspaceSummary",
    "AppWorkspaceTimingReport",
    "AppWorkspaceUpdate",
    "AppWorkspaceWriteResult",
]


class AppWorkspaceDiagnosticsReport(SQLModel):
    """What the browser preview observed on one run.

    Every field is attacker-influenced (an app the agent wrote emits the console
    output), so this shape is the outer bound and
    ``runtime_diagnostics.normalize_report`` caps the contents. The server
    accepts ``revision`` only when it exactly matches the current workspace,
    so an older iframe cannot relabel stale output as fresh evidence.
    """

    revision: int = Field(ge=1)
    build_status: str = "unknown"
    preview_status: str = "unknown"
    build_error: Optional[str] = None
    build_warnings: list[str] = Field(default_factory=list)
    runtime_errors: list[str] = Field(default_factory=list)
    console: list[dict] = Field(default_factory=list)
    rendered: Optional[dict] = None
    embedded_networks: list[dict] = Field(default_factory=list)
    steps: list[dict] = Field(default_factory=list)
    screenshot: Optional[str] = None


class AppWorkspaceTimingReport(SQLModel):
    """Latency aggregates one app host measured for its visitors.

    The outer shape only. ``runtime_timings.normalize_payload`` rejects any key
    it does not know, so the report cannot carry request bodies, query values,
    entity ids, or user ids: it holds route templates, counts, byte totals and
    fixed-width histograms.
    """

    reports: int = 1
    routes: dict[str, dict] = Field(default_factory=dict)
    screens: dict[str, dict] = Field(default_factory=dict)
    vitals: dict = Field(default_factory=dict)


class AppWorkspaceFetchRequest(SQLModel):
    """One outbound request a running app is asking Lodge to make for it.

    The outer bound only. Every field is written by app code, so
    ``outbound_fetch`` validates each one and the project's egress allowlist
    decides whether the host may be reached at all.
    """

    url: str
    method: str = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    body: Optional[str] = None


class AppWorkspaceFetchResponse(SQLModel):
    """What the app is told. Response headers are filtered, not passed through."""

    status: int
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""
    truncated: bool = False
