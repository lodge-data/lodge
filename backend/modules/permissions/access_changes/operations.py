"""The operations an access change set may contain.

Every object in a project's access setup can be created, changed or deleted:
dimensions, keys, classification and grant rules, project roles, member roles
and the records a person is linked to. A new object carries its id in the
draft, so a later operation in the same change can refer to it (a rule naming
a dimension the change also creates).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

MAX_OPERATIONS = 200
MAX_LINKED_RECORDS = 50


def _require_tag(schema: dict[str, Any]) -> None:
    """Publish ``op`` as required, so SDKs generate an exact tagged union.

    Python callers may omit it: each class's tag default fills it in.
    """
    required = schema.setdefault("required", [])
    if "op" not in required:
        required.insert(0, "op")


class _Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_extra=_require_tag)


class CreateDimension(_Operation):
    op: Literal["create_dimension"] = "create_dimension"
    id: uuid.UUID | None = None
    kind: Literal["scope", "marking"] = "scope"
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)


class RenameDimension(_Operation):
    op: Literal["rename_dimension"] = "rename_dimension"
    dimension_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)


class DeleteDimension(_Operation):
    op: Literal["delete_dimension"] = "delete_dimension"
    dimension_id: uuid.UUID


class CreateKey(_Operation):
    op: Literal["create_key"] = "create_key"
    id: uuid.UUID | None = None
    dimension_id: uuid.UUID
    value: str = Field(min_length=1, max_length=256)
    name: str | None = Field(default=None, max_length=200)
    sealed: bool = False


class RenameKey(_Operation):
    op: Literal["rename_key"] = "rename_key"
    dimension_id: uuid.UUID
    key_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)


class DeleteKey(_Operation):
    op: Literal["delete_key"] = "delete_key"
    dimension_id: uuid.UUID
    key_id: uuid.UUID


class CreateRule(_Operation):
    op: Literal["create_rule"] = "create_rule"
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    definition: dict[str, Any]


class UpdateRule(_Operation):
    op: Literal["update_rule"] = "update_rule"
    rule_id: uuid.UUID
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    enabled: bool | None = None
    definition: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> UpdateRule:
        if self.name is None and self.enabled is None and self.definition is None:
            raise ValueError("update_rule must change the name, enabled or definition")
        return self


class DeleteRule(_Operation):
    op: Literal["delete_rule"] = "delete_rule"
    rule_id: uuid.UUID


class CreateRole(_Operation):
    """A project role. Name its capabilities, or copy them from another role."""

    op: Literal["create_role"] = "create_role"
    id: uuid.UUID | None = None
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    capabilities: tuple[str, ...] | None = None
    copy_from_role_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_capability_source(self) -> CreateRole:
        if (self.capabilities is None) == (self.copy_from_role_id is None):
            raise ValueError("create_role needs capabilities or copy_from_role_id, not both")
        return self


class UpdateRole(_Operation):
    op: Literal["update_role"] = "update_role"
    role_id: uuid.UUID
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    capabilities: tuple[str, ...] | None = None


class DeleteRole(_Operation):
    op: Literal["delete_role"] = "delete_role"
    role_id: uuid.UUID


class SetMemberRole(_Operation):
    """Make a person a project member with this role, or change their role."""

    op: Literal["set_member_role"] = "set_member_role"
    user_id: uuid.UUID
    role_id: uuid.UUID


class RemoveMember(_Operation):
    op: Literal["remove_member"] = "remove_member"
    user_id: uuid.UUID


class SetPersonLinks(_Operation):
    """The complete list of records that represent this person (a coach's staff record)."""

    op: Literal["set_person_links"] = "set_person_links"
    principal_kind: Literal["user", "service_account", "guest"] = "user"
    principal_id: str = Field(min_length=1, max_length=200)
    entity_ids: tuple[uuid.UUID, ...] = Field(max_length=MAX_LINKED_RECORDS)


class ApproveRuleInputs(_Operation):
    """Approve what an existing data-reading rule reads, so it starts giving access.

    A rule that follows linked records gives nobody keys until a person
    approves its inputs. Creating or changing such a rule in a change approves
    them already; this operation is for a rule saved earlier without approval.
    """

    op: Literal["approve_rule_inputs"] = "approve_rule_inputs"
    rule_id: uuid.UUID


class RevokeRuleInputs(_Operation):
    """Withdraw input approvals, so the rule stops giving access from that content."""

    op: Literal["revoke_rule_inputs"] = "revoke_rule_inputs"
    rule_id: uuid.UUID
    approval_ids: tuple[uuid.UUID, ...] = Field(max_length=50)


Operation = Annotated[
    CreateDimension
    | RenameDimension
    | DeleteDimension
    | CreateKey
    | RenameKey
    | DeleteKey
    | CreateRule
    | UpdateRule
    | DeleteRule
    | CreateRole
    | UpdateRole
    | DeleteRole
    | SetMemberRole
    | RemoveMember
    | SetPersonLinks
    | ApproveRuleInputs
    | RevokeRuleInputs,
    Field(discriminator="op"),
]
OPERATIONS: TypeAdapter[list[Operation]] = TypeAdapter(list[Operation])
RULE_OPERATIONS = (CreateRule, UpdateRule, DeleteRule)
INPUT_OPERATIONS = (ApproveRuleInputs, RevokeRuleInputs)
FACT_OPERATIONS = (CreateRole, UpdateRole, DeleteRole, SetMemberRole, RemoveMember, SetPersonLinks)


class ChangeSetDraft(BaseModel):
    """What an agent submits: a title a person reads, and the operations in order."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=20_000)
    operations: list[Operation] = Field(min_length=1, max_length=MAX_OPERATIONS)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _strip_title(self) -> ChangeSetDraft:
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("title must not be blank")
        return self


def with_identifiers(operations: list[Operation]) -> list[Operation]:
    """Give every created object a fixed id, so preview, apply and revert agree on it."""
    return [
        operation.model_copy(update={"id": uuid.uuid4()})
        if isinstance(operation, (CreateDimension, CreateKey, CreateRule, CreateRole))
        and operation.id is None
        else operation
        for operation in operations
    ]


def dump(operations: list[Operation]) -> list[dict[str, Any]]:
    return [operation.model_dump(mode="json", exclude_none=True) for operation in operations]


def load(stored: list[dict[str, Any]]) -> list[Operation]:
    return OPERATIONS.validate_python(stored)


__all__ = [
    "FACT_OPERATIONS",
    "INPUT_OPERATIONS",
    "MAX_OPERATIONS",
    "RULE_OPERATIONS",
    "ApproveRuleInputs",
    "ChangeSetDraft",
    "CreateDimension",
    "CreateKey",
    "CreateRole",
    "CreateRule",
    "DeleteDimension",
    "DeleteKey",
    "DeleteRole",
    "DeleteRule",
    "Operation",
    "RemoveMember",
    "RenameDimension",
    "RenameKey",
    "RevokeRuleInputs",
    "SetMemberRole",
    "SetPersonLinks",
    "UpdateRole",
    "UpdateRule",
    "dump",
    "load",
    "with_identifiers",
]
