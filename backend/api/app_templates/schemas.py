"""Request and response shapes of the app template API (see docs/architecture/app-templates.md)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.models.app_templates import CATEGORIES, NAME_MAX_LENGTH, AppTemplateCategory


class AppTemplatePublish(BaseModel):
    app_id: uuid.UUID | None = None
    additional: list[uuid.UUID] = Field(default_factory=list)
    reviewed_snapshot: str | None = None
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH, description="Catalog card name.")
    description: str | None = Field(default=None, description="Catalog card description.")
    visibility: Literal["organization", "everyone"] = Field(
        default="organization",
        description=(
            "organization: installable in this project's organization. everyone: installable "
            "in any organization; requires a system administrator."
        ),
    )
    category: AppTemplateCategory | None = Field(
        default=None,
        description=(
            f"The store category the template is filed under: {', '.join(CATEGORIES)}. "
            "Null files it under none."
        ),
    )


class AppTemplateCard(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    visibility: str
    category: AppTemplateCategory | None
    version: int = Field(description="The latest published version, 1 for the first publish.")
    published_at: datetime


class EntityTypeSocket(BaseModel):
    name: str
    display_name: str
    description: str | None
    stratum: str
    states: list[str]
    properties: list[str] = Field(description="Declared properties, inherited ones included.")
    suggestion: str | None = Field(
        description="The target type this socket binds to by default, or null to add or skip."
    )


class RelationshipTypeSocket(BaseModel):
    name: str
    display_name: str
    description: str | None
    from_entity_type: str
    to_entity_type: str
    suggestion: str | None


class TemplateScreenshot(BaseModel):
    id: uuid.UUID
    content_type: str


class TemplateScreenshotList(BaseModel):
    screenshots: list[TemplateScreenshot] = Field(description="In listing order, cover first.")


class TemplateScreenshotOrder(BaseModel):
    ids: list[uuid.UUID] = Field(description="Every screenshot of the template, in the new order.")


class TemplateContents(BaseModel):
    """Names of what an install creates besides the app and the types."""

    operation_types: list[str]
    rules: list[str]
    pipelines: list[str]
    agent_tasks: list[str]
    functions: list[str]
    connectors: list[str]


class InstallableAppTemplate(AppTemplateCard):
    organization_name: str | None
    entity_types: list[EntityTypeSocket]
    relationship_types: list[RelationshipTypeSocket]
    contents: TemplateContents
    screenshots: list[TemplateScreenshot] = Field(description="In listing order, cover first.")


class AppTemplateList(BaseModel):
    templates: list[InstallableAppTemplate]


class NeedsFitItem(BaseModel):
    kind: str = Field(description="operation type, rule, function, agent task or pipeline.")
    name: str
    missing: list[str]
    definition: dict[str, Any] = Field(description="The complete template definition.")


class AppTemplateInstallResult(BaseModel):
    install_id: uuid.UUID
    app_workspace_id: uuid.UUID
    created: dict[str, int] = Field(description="How many of each kind the install created.")
    needs_fit: list[NeedsFitItem]
    fit_prompt: str = Field(description="The first message of the fit pass agent conversation.")


class PackageRequest(BaseModel):
    app_id: uuid.UUID
    additional: list[uuid.UUID] | None = None


class PackageItem(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    reason: str | None
    mentioned_in_code: bool


class PackageReview(BaseModel):
    items: list[PackageItem]
    additional: list[uuid.UUID]
    problems: list[str]
    digest: str
    publication: AppTemplateCard | None
