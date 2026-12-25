"""The access setup document as the API publishes it (``setup_document``)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field


class AccessRuleOutline(BaseModel):
    """A rule as a heading and the keys any one of which opens its records."""

    heading: str
    items: list[str]


class AccessInputSource(BaseModel):
    """An active mapping that writes a relationship a grant follows."""

    mapping_id: uuid.UUID
    name: str
    relationship_types: list[str]
    materialization_id: uuid.UUID | None = Field(
        description="The newest certified revision of its table, when it has one."
    )


class AccessInputApproval(BaseModel):
    """Whether a person approved what a data-reading rule reads."""

    required: bool
    state: Literal["not_needed", "approved", "in_review", "missing"]
    approval_ids: list[uuid.UUID]
    sources: list[AccessInputSource]


class AccessSetupProject(BaseModel):
    id: uuid.UUID
    name: str


class AccessKeyRecord(BaseModel):
    """The record a key stands for."""

    record_id: uuid.UUID
    label: str
    state: Literal["current", "archived", "merged", "unavailable"]
    merged_into: uuid.UUID | None


class AccessSetupKey(BaseModel):
    id: uuid.UUID
    value: str
    name: str
    sealed: bool
    record: AccessKeyRecord | None


class AccessSetupDimension(BaseModel):
    id: uuid.UUID
    kind: Literal["scope", "marking"]
    key: str
    name: str
    case_sensitive: bool
    keys: list[AccessSetupKey]


class AccessSetupRule(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    enabled: bool
    version: int
    applied: bool = Field(description="Whether this version has reached every record and person.")
    managed_for: str | None
    description: str = Field(description="What the rule does, in one sentence.")
    outline: AccessRuleOutline | None
    definition: dict[str, Any] = Field(
        description="The rule as create_rule and update_rule accept it."
    )
    input_approval: AccessInputApproval


class AccessSetupRole(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    description: str | None
    builtin: bool
    project_role: bool = Field(description="Whether the role belongs to this project only.")
    capabilities: list[str]


class AccessSetupMember(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    role_id: uuid.UUID | None
    role_key: str | None
    role_name: str | None
    owner: bool


class AccessPersonLink(BaseModel):
    """The records that represent one person."""

    principal_kind: str
    principal_id: str
    entity_ids: list[uuid.UUID]


class AccessCapability(BaseModel):
    key: str
    description: str


class AccessSetup(BaseModel):
    """A project's whole access setup. Its ids are the ones change operations accept."""

    project: AccessSetupProject
    dimensions: list[AccessSetupDimension]
    rules: list[AccessSetupRule]
    roles: list[AccessSetupRole]
    members: list[AccessSetupMember]
    person_links: list[AccessPersonLink]
    capabilities: list[AccessCapability]
