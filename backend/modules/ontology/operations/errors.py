"""Shared ontology operation exceptions."""

from __future__ import annotations

import uuid


class OperationValidationError(ValueError):
    """The operation request is structurally invalid."""


class OperationPolicyError(PermissionError):
    """The caller or run failed an operation policy gate."""


class OpenOperationRunConflict(OperationValidationError):
    """A non-terminal run already owns this operation/target pair."""

    code = "operation_run_already_open"

    def __init__(self, *, run_id: uuid.UUID, status: str) -> None:
        self.run_id = run_id
        self.status = status
        super().__init__("An open run of this operation already exists for the target.")

    def as_detail(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": str(self),
            "existing_run": {"id": str(self.run_id), "status": self.status},
        }


class OperationTypeNameConflict(OperationValidationError):
    """An active operation type in the same project scope already uses this name.

    Operation type names are the project-wide identifier that agents, branch
    merges and asset locators resolve, so one name cannot be reused for a
    second target entity type. The detail names the existing type so a caller
    can pick a distinct name or update the existing one.
    """

    code = "operation_type_name_taken"

    def __init__(
        self,
        *,
        name: str,
        existing_id: uuid.UUID,
        existing_target_entity_type: str,
        requested_target_entity_type: str,
    ) -> None:
        self.name = name
        self.existing_id = existing_id
        self.existing_target_entity_type = existing_target_entity_type
        self.requested_target_entity_type = requested_target_entity_type
        if existing_target_entity_type == requested_target_entity_type:
            reason = (
                f"An active operation type named {name!r} already exists on "
                f"{existing_target_entity_type!r}; update it instead of creating it again."
            )
        else:
            reason = (
                f"An active operation type named {name!r} already exists on "
                f"{existing_target_entity_type!r}. Operation type names are unique within a "
                f"project, so choose a different name for the {requested_target_entity_type!r} "
                "action."
            )
        super().__init__(reason)

    def as_detail(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": str(self),
            "existing_operation_type": {
                "id": str(self.existing_id),
                "name": self.name,
                "target_entity_type": self.existing_target_entity_type,
            },
        }
