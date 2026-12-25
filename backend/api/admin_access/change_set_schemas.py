"""Access change sets as the API publishes them (``access_changes.reads``).

Operations, previews and applied results are stored when they are made and read
back later, some by a newer version of Lodge than the one that wrote them. The
models of stored JSON therefore allow fields they do not name, and a field that
not every stored version has is optional.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.api.admin_access.setup_schemas import AccessRuleOutline
from backend.api.response_models import IsoTimestamp, SparseResponse

_STORED = ConfigDict(extra="allow")


class AccessChangeValidation(BaseModel):
    valid: bool
    error: str | None
    operation: int | None = Field(description="1-based index of the operation that failed.")


class AccessChangeOperation(BaseModel):
    """One stored step of a change: its ``op`` tag and the fields that step takes."""

    model_config = _STORED

    op: str


class AccessRecordGroup(BaseModel):
    """A kind of record people are counted against, such as athletes."""

    model_config = _STORED

    key: str
    asset_kind: str
    entity_type: str | None
    singular: str
    plural: str
    total: int


class AccessChangePersonCounts(BaseModel):
    """What one person sees of one kind of record, before and after the change."""

    model_config = _STORED

    total: int
    before: int
    after: int
    gained: list[str] = Field(description="Ids of the records this person starts seeing.")
    lost: list[str] = Field(description="Ids of the records this person stops seeing.")
    after_digest: str


class AccessChangePerson(BaseModel):
    model_config = _STORED

    ref: str
    kind: str
    principal_id: str
    name: str
    email: str | None
    role: str | None
    administrator: bool
    changed: bool
    groups: dict[str, AccessChangePersonCounts] = Field(description="Keyed by record group.")


class AccessChangeRule(SparseResponse):
    """A rule the change creates, changes or deletes."""

    model_config = _STORED

    id: str
    name: str
    change: str = Field(
        description="created, changed, deleted, inputs_approved or inputs_withdrawn."
    )
    enabled: bool
    description: str
    outline: AccessRuleOutline | None = None
    records_matched: int | None = Field(
        default=None, description="Restricting rules: how many records the rule covers."
    )
    records_closed: int | None = Field(
        default=None, description="Restricting rules: how many of those nobody can open."
    )
    people_given_access: int | None = Field(
        default=None, description="Granting rules: how many people it gives keys to."
    )


class AccessChangeInputSource(BaseModel):
    model_config = _STORED

    mapping_id: str
    name: str
    relationship_types: list[str]
    materialization_id: str | None


class AccessChangeInput(BaseModel):
    """What approving the change also approves for one data-reading rule."""

    model_config = _STORED

    rule: str
    name: str
    sources: list[AccessChangeInputSource]
    message: str


class AccessChangeWarning(SparseResponse):
    model_config = _STORED

    code: str
    message: str
    severity: str = Field(description="serious when someone loses access, otherwise review.")
    ref: str | None = None
    group: str | None = None
    rule: str | None = None


class AccessChangePreview(SparseResponse):
    """Who gains and who loses what if the change is approved.

    A preview that was cancelled or could not be made has ``cancelled`` or
    ``error`` instead.
    """

    model_config = _STORED

    kind: str | None = None
    inputs: list[AccessChangeInput] | None = None
    change_set_id: str | None = None
    groups: list[AccessRecordGroup] | None = None
    people: list[AccessChangePerson] | None = None
    rules: list[AccessChangeRule] | None = None
    warnings: list[AccessChangeWarning] | None = None
    new_keys: int | None = Field(
        default=None, description="How many keys the change would add to dimensions."
    )
    error: str | None = None
    cancelled: bool | None = None


class AccessChangePreviewJob(BaseModel):
    job_id: uuid.UUID
    status: str
    processed: int
    total: int | None
    error: str | None
    result: AccessChangePreview | None


class AccessChangeLeftover(BaseModel):
    """A key or dimension the change meant to delete, and why it was kept."""

    model_config = _STORED

    op: str
    id: str
    message: str


class AccessChangeResult(SparseResponse):
    """What approving the change did."""

    model_config = _STORED

    input_approvals: list[str] | None = None
    changed_rule_ids: list[str] | None = None
    deferred: list[AccessChangeOperation] | None = None
    cleanup_left: list[AccessChangeLeftover] | None = None


class AccessChangeApplyingJob(BaseModel):
    """Work the approval started, with its progress."""

    job_id: uuid.UUID
    kind: str
    status: str
    processed: int
    total: int | None
    started_at: IsoTimestamp | None
    rule_name: str | None
    source_kind: str | None
    mapping_name: str | None


class AccessChange(BaseModel):
    """A drafted access change, its preview and what became of it."""

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    summary: str
    status: Literal["pending", "applied", "rejected", "reverted"]
    operations: list[AccessChangeOperation]
    idempotency_key: str | None
    requested_by_user_id: uuid.UUID
    requested_via: Literal["in_app_agent", "api_key", "mcp", "session"]
    input_request_id: uuid.UUID | None = Field(
        description="The decision card that asks a person to approve this change."
    )
    preview: AccessChangePreviewJob | None
    decided_by_user_id: uuid.UUID | None
    decided_at: IsoTimestamp | None
    decision_note: str | None
    applied_result: AccessChangeResult | None
    finishing: bool = Field(description="True while keys the change stopped using are removed.")
    applying: list[AccessChangeApplyingJob]
    reverted_by_user_id: uuid.UUID | None
    reverted_at: IsoTimestamp | None
    created_at: IsoTimestamp


class AccessChangeList(BaseModel):
    change_sets: list[AccessChange]
