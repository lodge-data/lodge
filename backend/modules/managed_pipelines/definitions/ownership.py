"""Who a pipeline's actorless runs act as, and who may decide that.

A run without an initiating person (schedule, stream, connector completion)
runs as the definition's owner (``actor_access.run_actor``). The owner's data
authority therefore stands behind whatever the definition reads, writes,
delivers and when it fires. Two rules keep that authority with the person who
chose that behaviour:

* Naming somebody other than yourself as owner is a tenant-administrator act.
* An edit to behaviour (anything but the name and description) by somebody
  other than the owner hands ownership to the editor. The previous owner never
  approved the new behaviour, so it must not run on their authority. A tenant
  administrator who wants to keep the previous owner names them explicitly in
  the same edit.

Calls without an actor are trusted internal maintenance and keep the owner.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Optional

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import (
    ManagedPipelinePermissionError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.validation.refs import tenant_matches

#: Definition fields whose edit leaves the pipeline's behaviour unchanged.
PRESENTATION_FIELDS = frozenset({"name", "description"})

_ASSIGN_REFUSAL = "Only a tenant administrator can make someone else this pipeline's owner"


def validate_owner(
    session: Session,
    project: Project,
    owner_id: Optional[uuid.UUID],
    *,
    actor_id: Optional[uuid.UUID],
) -> None:
    """Refuse an owner who cannot hold authority in this project's tenant.

    A tenant-less global administrator may own a pipeline only by taking it
    themselves; nobody else can lend their authority to a tenant's pipeline.
    """
    if owner_id is None:
        return
    owner = session.get(User, owner_id)
    if owner is None or not owner.is_active:
        raise ManagedPipelineValidationError("owner_id references a missing or inactive user")
    if tenant_matches(owner.tenant_id, project):
        return
    if owner.is_admin and owner.tenant_id is None and owner_id == actor_id:
        return
    raise ManagedPipelineValidationError("owner_id belongs to a different tenant")


def creation_owner(
    session: Session,
    project: Project,
    *,
    requested_owner_id: Optional[uuid.UUID],
    actor_id: Optional[uuid.UUID],
    actor_is_administrator: bool,
) -> Optional[uuid.UUID]:
    """The owner of a new definition: the creator unless an administrator names another."""
    if requested_owner_id is not None:
        if actor_id is not None and requested_owner_id != actor_id and not actor_is_administrator:
            raise ManagedPipelinePermissionError(_ASSIGN_REFUSAL)
        validate_owner(session, project, requested_owner_id, actor_id=actor_id)
        return requested_owner_id
    if actor_id is not None:
        validate_owner(session, project, actor_id, actor_id=actor_id)
        return actor_id
    try:
        validate_owner(session, project, project.owner_id, actor_id=None)
    except ManagedPipelineValidationError:
        return None
    return project.owner_id


def owner_after_edit(
    session: Session,
    project: Project,
    definition: ManagedPipelineDefinition,
    *,
    changed_fields: Iterable[str],
    requested_owner_id: Optional[uuid.UUID],
    owner_requested: bool,
    actor_id: Optional[uuid.UUID],
    actor_is_administrator: bool,
) -> Optional[uuid.UUID]:
    """The owner a definition must have once this edit lands."""
    current = definition.owner_id
    changes_behaviour = bool(set(changed_fields) - PRESENTATION_FIELDS - {"owner_id"})
    if owner_requested:
        target = requested_owner_id
    elif changes_behaviour and actor_id is not None:
        target = actor_id
    else:
        target = current
    if actor_id is not None and target != actor_id and not actor_is_administrator:
        # Keeping somebody else as owner across a behaviour change, or moving
        # ownership to anyone but yourself, lends that person's authority.
        if target != current or changes_behaviour:
            raise ManagedPipelinePermissionError(_ASSIGN_REFUSAL)
    if target != current:
        validate_owner(session, project, target, actor_id=actor_id)
    return target


__all__ = [
    "PRESENTATION_FIELDS",
    "creation_owner",
    "owner_after_edit",
    "validate_owner",
]
