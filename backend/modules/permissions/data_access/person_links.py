"""The records that represent a person, read by linked-record grant rules."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.authority import Actor, needs_of, require
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.grants import enabled_grant_rules
from backend.modules.permissions.data_access.link_targets import link_states
from backend.modules.permissions.data_access.rules import GrantRule


class LinkError(ValueError):
    """The links cannot be saved as written."""


def linked_entity_ids(
    session: Session, project_id: uuid.UUID, principal_kind: str, principal_id: str
) -> list[uuid.UUID]:
    return sorted(
        session.execute(
            text(
                "SELECT entity_id FROM access_principal_links WHERE "
                "project_id=:project AND principal_kind=:kind AND principal_id=:id"
            ),
            {"project": project_id, "kind": principal_kind, "id": principal_id},
        ).scalars(),
        key=str,
    )


_STALE_MESSAGES = {
    "merged": "{name} was merged into another record. Link the record it was merged into.",
    "archived": "{name} is archived. Link its current record instead.",
    "branch": "{name} exists only on a branch. Link a record on Main.",
}


def _refuse_stale(session: Session, project_id: uuid.UUID, added: set[uuid.UUID]) -> None:
    states = link_states(session, project_id, added)
    for entity_id in sorted(added, key=str):
        record = states.get(entity_id)
        if record is not None and record.state != "live":
            raise LinkError(_STALE_MESSAGES[record.state].format(name=record.name))


def replace_links(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    principal_kind: str,
    principal_id: str,
    entity_ids: Iterable[uuid.UUID],
) -> list[uuid.UUID]:
    """Make these the person's linked records; returns the records linked before.

    Linking a new record can give the person keys through a linked-record grant
    rule, so it needs the authority those rules need. Unlinking only removes.
    A newly linked record must be live and Main's; a link kept unchanged stays
    saveable after its record goes stale, so other edits are never blocked.
    """
    ids = sorted(set(entity_ids), key=str)
    found = session.execute(
        text("SELECT count(*) FROM entities WHERE project_id = :project AND id = ANY(:ids)"),
        {"project": project_id, "ids": ids},
    ).scalar_one()
    if found != len(ids):
        raise LinkError("A record you can see does not exist in this project")
    previous = linked_entity_ids(session, project_id, principal_kind, principal_id)
    added = set(ids) - set(previous)
    if added:
        _refuse_stale(session, project_id, added)
        required = set()
        for stored in enabled_grant_rules(session, project_id):
            if (
                isinstance(stored.rule, GrantRule)
                and stored.rule.selector.source == "linked_entity"
            ):
                required.update(needs_of(session, project_id, stored.rule))
        require(session, project_id, actor, required)
    authorize_configuration_write(
        session,
        project_id,
        actor.user_id,
        operation="links",
        targets=[f"{principal_kind}:{principal_id}"],
    )
    session.execute(
        text(
            "DELETE FROM access_principal_links WHERE project_id = :project "
            "AND principal_kind = :kind AND principal_id = :id"
        ),
        {"project": project_id, "kind": principal_kind, "id": principal_id},
    )
    for entity_id in ids:
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
                "principal_id, entity_id, linked_by) SELECT tenant_id, id, :kind, :id, "
                ":entity, :by FROM projects WHERE id = :project"
            ),
            {
                "project": project_id,
                "kind": principal_kind,
                "id": principal_id,
                "entity": entity_id,
                "by": actor.user_id,
            },
        )
    return previous
