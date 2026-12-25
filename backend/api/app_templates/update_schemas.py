"""Request and response shapes of app template installs and updates (docs/architecture/app-templates.md)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from backend.api.app_templates.schemas import EntityTypeSocket, RelationshipTypeSocket
from backend.modules.app_templates import SocketChoice
from backend.modules.app_templates.app_merge import Choice


class AppTemplateInstallSummary(BaseModel):
    id: uuid.UUID
    app_workspace_id: uuid.UUID
    app_name: str
    template_id: uuid.UUID | None
    template_name: str | None
    template_status: Literal["available", "unpublished", "deleted"] = Field(
        description="available: still published and installable here. unpublished: archived "
        "or no longer visible to this project. deleted: the template project is gone."
    )
    version: int | None = Field(description="The template version the app is on.")
    latest_version: int | None = Field(description="The latest version, when available.")
    update_available: bool
    installed_at: datetime
    last_updated_at: datetime | None


class AppTemplateInstallList(BaseModel):
    installs: list[AppTemplateInstallSummary]


class AppTemplateUpdateRequest(BaseModel):
    to_version: int | None = Field(
        default=None, ge=1, description="The version to update to; the latest when omitted."
    )
    entity_types: dict[str, SocketChoice] = Field(
        default_factory=dict,
        description="bind, add or skip for each entity type socket new in that version.",
    )
    relationship_types: dict[str, SocketChoice] = Field(
        default_factory=dict,
        description="bind, add or skip for each relationship type socket new in that version.",
    )


class FileAnswer(BaseModel):
    content: str | None = Field(default=None, description="The file's resolved text.")
    delete: bool = Field(default=False, description="Delete the file instead.")

    @model_validator(mode="after")
    def _one(self) -> FileAnswer:
        if (self.content is None) == (not self.delete):
            raise ValueError("Give either content or delete: true.")
        return self


class AppTemplateUpdateApply(AppTemplateUpdateRequest):
    to_version: int = Field(ge=1, description="The version the preview was for.")
    digest: str = Field(description="The preview's digest; refused when anything changed since.")
    files: dict[str, FileAnswer] = Field(
        default_factory=dict, description="An answer for every conflicted file, by path."
    )
    dependencies: dict[str, Choice] = Field(
        default_factory=dict, description="yours or template for every conflicted package."
    )
    definitions: dict[uuid.UUID, Choice] = Field(
        default_factory=dict,
        description="yours or template for every conflicted definition, by its source_id.",
    )


class NewRelationshipSocket(RelationshipTypeSocket):
    resolved_from: str | None = Field(
        description="Your type at the from end when that end is already bound, else the suggestion."
    )
    resolved_to: str | None


class NewSockets(BaseModel):
    entity_types: list[EntityTypeSocket]
    relationship_types: list[NewRelationshipSocket]


class TypeChangeItem(BaseModel):
    kind: Literal["entity type", "relationship type"]
    socket: str = Field(description="The template's type name.")
    target: str | None = Field(description="Your type the change is about.")
    summary: str
    action: Literal["apply", "review"] = Field(
        description="apply: the update makes this change. review: it does not; listed for you."
    )


class DefinitionChangeItem(BaseModel):
    kind: str
    source_id: uuid.UUID = Field(description="The template's id for the definition.")
    name: str
    action: Literal["install", "update", "conflict", "needs_fit", "review"]
    summary: str
    missing: list[str]
    yours: dict[str, Any] | None = Field(description="Your definition, for a conflict.")
    template: dict[str, Any] | None = Field(description="The template's new definition.")
    installed_id: uuid.UUID | None


class FileChangeItem(BaseModel):
    path: str
    status: Literal["added", "updated", "merged", "removed", "conflict"]
    conflict: Literal["both_changed", "both_added", "you_deleted", "template_deleted"] | None
    base: str | None = Field(description="The file as Lodge last wrote it.")
    ours: str | None = Field(description="The file now.")
    theirs: str | None = Field(description="The file in the new version.")
    result: str | None = Field(
        description="What the update writes; null deletes. A conflict's text carries markers."
    )


class DependencyChangeItem(BaseModel):
    name: str
    status: Literal["added", "updated", "removed", "conflict"]
    base: str | None
    ours: str | None
    theirs: str | None
    result: str | None


class AppTemplateUpdatePreview(BaseModel):
    install_id: uuid.UUID
    template_id: uuid.UUID
    template_name: str
    app_workspace_id: uuid.UUID
    app_name: str
    from_version: int
    to_version: int
    app_revision: int
    new_sockets: NewSockets
    unanswered: list[str] = Field(description="New sockets still without an answer.")
    type_changes: list[TypeChangeItem]
    definitions: list[DefinitionChangeItem]
    files: list[FileChangeItem] = Field(description="Every file the update changes.")
    dependencies: list[DependencyChangeItem]
    source_directories: list[str]
    conflicts: int
    digest: str


class AppTemplateUpdateResult(BaseModel):
    from_version: int
    to_version: int
    updated_at: datetime
    app_revision: int
    files: dict[str, str] = Field(description="Path -> what the update did to it.")
    type_changes: list[TypeChangeItem]
    installed: list[dict[str, str]]
    updated: list[str]
    kept: list[str]
    needs_fit: list[DefinitionChangeItem]
    review: list[DefinitionChangeItem]
    fit_prompt: str | None = Field(
        description="When something needs fit or review: the first message of an agent "
        "conversation that finishes the update."
    )
