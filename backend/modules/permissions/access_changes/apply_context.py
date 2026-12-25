"""What every access change operation runs with: who applies it, and what it did.

Shared by the operation modules. ``Context`` carries the session, the project,
the approver and the running ``Applied`` record of inverses and audits.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.input_sources import MappingSource
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)


class ChangeSetError(ValueError):
    """An operation cannot be applied. ``status`` is the HTTP status it maps to."""

    def __init__(self, index: int | None, message: str, status: int = 400) -> None:
        self.index = index
        self.status = status
        prefix = f"Operation {index + 1}: " if index is not None else ""
        super().__init__(f"{prefix}{message}")


@dataclass(frozen=True)
class Approver:
    """Who the change is applied as.

    ``validating`` is the draft check: the drafter stands in for the approver,
    scope authority is assumed (the approver's own authority is checked when
    they approve), and the role ceiling and membership checks, which depend on
    the approver, are left to approval.
    """

    user: AuthUser | None
    actor: Actor
    tenant_capabilities: frozenset[str]
    project_capabilities: frozenset[str]
    validating: bool = False

    @classmethod
    def for_validation(cls, user: AuthUser | None, user_id: uuid.UUID) -> Approver:
        return cls(
            user=user,
            actor=Actor(user_id, administrator=True),
            tenant_capabilities=KNOWN_CAPABILITIES,
            project_capabilities=KNOWN_CAPABILITIES,
            validating=True,
        )


@dataclass
class Applied:
    inverse: list[ops.Operation] = field(default_factory=list)
    input_approvals: list[str] = field(default_factory=list)
    changed_rule_ids: set[uuid.UUID] = field(default_factory=set)
    links_changed: bool = False
    # Rules whose inputs this change approves, or whose approvals it withdraws.
    inputs_approved: set[uuid.UUID] = field(default_factory=set)
    inputs_revoked: dict[uuid.UUID, frozenset[uuid.UUID]] = field(default_factory=dict)
    # Audit events written in the caller's transaction, delivered after it commits.
    audit_ids: list[str] = field(default_factory=list)
    # Key and dimension deletes still referenced by rules this change removed.
    # The records keep those keys until the worker finishes removing the rules.
    deferred: list[ops.Operation] = field(default_factory=list)

    def result(self) -> dict[str, Any]:
        return {
            "input_approvals": self.input_approvals,
            "changed_rule_ids": sorted(str(rule_id) for rule_id in self.changed_rule_ids),
            "deferred": ops.dump(self.deferred),
        }


@dataclass
class Context:
    session: Session
    project: Project
    approver: Approver
    change_set_id: uuid.UUID | None
    applied: Applied
    # The mappings that write relationships, read before any operation runs:
    # a rule saved in this transaction hides what it may restrict until applied.
    relationship_sources: list[MappingSource] = field(default_factory=list)

    @property
    def project_id(self) -> uuid.UUID:
        return self.project.id

    def authorize(self, operation: str, target: object) -> None:
        authorize_configuration_write(
            self.session,
            self.project_id,
            self.approver.actor.user_id,
            operation=operation,
            targets=[str(target)],
        )

    def audit(self, event: str, target_type: str, target_id: object, **details: Any) -> None:
        if self.approver.validating:
            return
        event_id = record_event(
            session=self.session,
            event_type=event,
            actor=self.approver.user,
            target_type=target_type,
            target_id=str(target_id),
            details={
                "project_id": str(self.project_id),
                "change_set_id": str(self.change_set_id),
                **details,
            },
            required=True,
            defer_commit=True,
        )
        assert event_id is not None
        self.applied.audit_ids.append(event_id)
