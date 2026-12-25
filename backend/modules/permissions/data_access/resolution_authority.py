"""Keep graph activation inside the same current input-authority boundary."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.authority import Need, require
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.input_approvals import input_needs
from backend.modules.permissions.data_access.rule_store import StoredRule, list_rules


def resolution_rule_versions(session: Session, project_id: uuid.UUID) -> dict:
    return session.scalar(
        text(
            "SELECT coalesce(jsonb_object_agg(id::text,jsonb_build_object('version',version,"
            "'definition',definition)),'{}'::jsonb) FROM access_rules WHERE project_id=:p "
            "AND enabled AND watch_kinds && ARRAY['entity','relationship'] "
            "AND coalesce(definition->>'target','record')='record'"
        ),
        {"p": project_id},
    )


def resolution_rules(session: Session, project_id: uuid.UUID) -> list[StoredRule]:
    identifiers = set(
        session.execute(
            text(
                "SELECT id FROM access_rules WHERE project_id=:p AND enabled "
                "AND watch_kinds && ARRAY['entity','relationship'] "
                "AND coalesce(definition->>'target','record')='record'"
            ),
            {"p": project_id},
        ).scalars()
    )
    return [stored for stored in list_rules(session, project_id) if stored.id in identifiers]


def require_resolution_authority(
    session: Session, project_id: uuid.UUID, actor_id: uuid.UUID | None
) -> None:
    rules = resolution_rules(session, project_id)
    if not rules:
        return
    if actor_id is None:
        raise PermissionError("Review this resolution's protected inputs before applying it")
    needs: set[Need] = set()
    for stored in rules:
        needs.update(input_needs(session, stored))
    require(session, project_id, persisted_actor(session, project_id, actor_id), needs)


def resolution_actor_admitted(
    session: Session, project_id: uuid.UUID, actor_id: uuid.UUID | None
) -> bool:
    try:
        require_resolution_authority(session, project_id, actor_id)
        return True
    except PermissionError:
        return False


def lock_resolution_authority(session: Session, project_id: uuid.UUID, actor_id: uuid.UUID) -> None:
    """Serialize publication with the existing current-authority invalidation boundary."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    )
    require_resolution_authority(session, project_id, actor_id)
