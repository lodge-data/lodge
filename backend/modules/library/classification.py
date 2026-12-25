"""Moving or editing folders cannot bypass classification authority."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.tenant_capabilities import is_administrator
from backend.modules.library.operations import AccessTransition
from backend.modules.permissions.data_access.admin_writes import authorize_admin_read
from backend.modules.permissions.data_access.authority import Action, Actor, Need, require
from backend.modules.permissions.data_access.dimension_names import key_in_project


def _scopes(clauses: list[dict]) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
    return {
        uuid.UUID(clause["dimension_id"]): frozenset(
            uuid.UUID(key) for key in clause["acceptable_keys"]
        )
        for clause in clauses
    }


def require_transition_authority(
    session: Session,
    project_id: uuid.UUID,
    actor: AuthUser,
    transitions: Iterable[AccessTransition],
) -> None:
    changes = list(transitions)
    if not changes:
        return
    if actor.principal_kind != "user" or actor.api_key_id is not None:
        raise PermissionError(
            "A person with classification authority must approve this access change."
        )
    actor_id = uuid.UUID(actor.user_id)
    authorize_admin_read(session, project_id, actor_id)
    marking_ids = {
        key for change in changes for key in (*change.from_markings, *change.to_markings)
    }
    dimensions: dict[uuid.UUID, uuid.UUID] = (
        {
            key: dimension
            for key, dimension in session.execute(
                text(
                    "SELECT id, dimension_id FROM access_keys "
                    f"WHERE {key_in_project('id', ':project')} AND id=ANY(:ids)"
                ),
                {"project": project_id, "ids": list(marking_ids)},
            )
        }
        if marking_ids
        else {}
    )
    if set(dimensions) != marking_ids:
        raise ValueError("One or more access markings do not belong to this project.")
    needs: set[Need] = set()
    for change in changes:
        before, after = _scopes(change.from_scopes), _scopes(change.to_scopes)
        for dimension in before.keys() | after.keys():
            if before.get(dimension) == after.get(dimension):
                continue
            needs.update(Need(Action.REMOVE, dimension, key) for key in before.get(dimension, ()))
            needs.update(Need(Action.ASSIGN, dimension, key) for key in after.get(dimension, ()))
        needs.update(
            Need(Action.REMOVE, dimensions[key], key)
            for key in set(change.from_markings) - set(change.to_markings)
        )
        needs.update(
            Need(Action.ASSIGN, dimensions[key], key)
            for key in set(change.to_markings) - set(change.from_markings)
        )
    require(session, project_id, Actor(actor_id, administrator=is_administrator(actor)), needs)
