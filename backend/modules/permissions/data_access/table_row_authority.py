"""Current human authority for changing captured raw-row requirements."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.authority import Action, Actor, Need, require
from backend.modules.permissions.data_access.dimension_names import key_in_project
from backend.modules.permissions.data_access.grant_inputs import may_change_access, persisted_actor


def _needs(
    session: Session,
    project: uuid.UUID,
    tuple_ids: Iterable[str],
    action: Action,
) -> set[Need]:
    identifiers = {uuid.UUID(identifier) for identifier in tuple_ids}
    if not identifiers:
        return set()
    rows = session.execute(
        text(
            "SELECT id,scope_requirements,markings FROM access_tuples "
            "WHERE project_id=:p AND id=ANY(:ids)"
        ),
        {"p": project, "ids": list(identifiers)},
    ).all()
    if {row.id for row in rows} != identifiers:
        raise PermissionError("Row governance references an unavailable project restriction")
    needs: set[Need] = set()
    markings: set[uuid.UUID] = set()
    for row in rows:
        for scope in row.scope_requirements:
            dimension = uuid.UUID(scope["dimension_id"])
            keys = scope["acceptable_keys"]
            if keys:
                needs.update(Need(action, dimension, uuid.UUID(key)) for key in keys)
            else:
                needs.add(Need(action, dimension))
        markings.update(row.markings)
    for key, dimension in session.execute(
        text(
            f"SELECT id,dimension_id FROM access_keys WHERE {key_in_project('id', ':p')} "
            "AND id=ANY(:ids)"
        ),
        {"p": project, "ids": list(markings)},
    ):
        needs.add(Need(action, dimension, key))
        markings.remove(key)
    if markings:
        raise PermissionError("A row governance marking is unavailable")
    return needs


def require_row_administrator(session: Session, project: uuid.UUID, actor_id: uuid.UUID) -> Actor:
    actor = persisted_actor(session, project, actor_id)
    if not may_change_access(session, project, actor):
        raise PermissionError("Raw row access review requires access administration permission")
    return actor


class RowRuleAuthority:
    def __init__(self, session: Session, project: uuid.UUID, actor_id: uuid.UUID | None):
        if actor_id is None:
            raise PermissionError(
                "Raw row access changes require their persisted initiating person"
            )
        self.session, self.project, self.actor_id = session, project, actor_id
        self.actor = require_row_administrator(session, project, actor_id)
        self.snapshot = self._snapshot()

    def _snapshot(self):
        return self.session.scalar(
            text("SELECT lodge_private.aggregate_authority_inputs(:p,:actor)"),
            {"p": self.project, "actor": self.actor_id},
        )

    def check(self, assigned: Iterable[str], removed: Iterable[str]) -> None:
        needs = _needs(self.session, self.project, assigned, Action.ASSIGN)
        needs.update(_needs(self.session, self.project, removed, Action.REMOVE))
        require(self.session, self.project, self.actor, needs)

    def fence(self) -> None:
        # Configuration writers share the project lock. The user row lock also
        # prevents concurrent suspension between this recheck and publication.
        self.session.execute(
            text("SELECT id FROM users WHERE id=:id FOR SHARE"), {"id": self.actor_id}
        )
        persisted_actor(self.session, self.project, self.actor_id)
        if self._snapshot() != self.snapshot:
            raise PermissionError("The row reviewer's authority changed during the scan")
