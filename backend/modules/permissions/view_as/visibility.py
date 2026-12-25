"""What a viewed person may open, written where row security reads it.

Runs on the governance worker. Every session reads under its own id, never
the viewed person's, and the database policies filter its requests through
the rows written here for that id:

* a real person or guest gets a copy of their own visibility rows, except a
  guest who has not signed in yet, who has none: their view goes through the
  grant rules from the facts their first sign-in gives them (see ``invited``);
* a hypothetical person's facts (role, groups, linked records, verified
  claims) go through the same enabled grant rules, input approvals and key
  matching every real principal goes through, and each access tuple of the
  project is kept when those grants permit it. Keys a rule would create for a
  value nobody holds yet are matched to stand-ins and never created.

Either way, the view never exceeds the administrator's own clearance: a
tuple carrying a marking they are not cleared for is left out, and counted on
the session so the banner says so. An administrator has no marking bypass
anywhere else, and viewing as someone cleared must not become one.

Tuples that need a personal sharing key are left out too: an item
shared with named people, including everything in a person's My files, stays
theirs alone, as it does against administrators everywhere else. Because the
session's id is nobody's, the owner-only My files folder policy hides those
folders too. Nothing else is written: no grant, link, membership or person.

Ending a session removes its rows, and starting one removes the rows of every
ended or expired session of the project, so none outlive their session.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import PrincipalKind
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.view_as import AccessViewSession
from backend.models.base import utcnow
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import group_grants_for_groups_on_project
from backend.modules.permissions.access_changes.model import requirement_from_tuple
from backend.modules.permissions.data_access.evaluation import PrincipalFacts
from backend.modules.permissions.data_access.grants import (
    GrantContent,
    GrantSource,
    desired_grants,
    enabled_grant_rules,
)
from backend.modules.permissions.data_access.impact import LookupResolver
from backend.modules.permissions.data_access.principal_facts import principal_facts
from backend.modules.permissions.data_access.record_source import records_by_id
from backend.modules.permissions.data_access.tuples import PrincipalGrants
from backend.modules.permissions.role_definitions import resolved_capabilities
from backend.modules.permissions.view_as.invited import first_sign_in_facts, invited_guest
from backend.modules.permissions.view_as.subjects import Subject

PRINCIPAL_KINDS: dict[str, PrincipalKind] = {
    "user": "user",
    "hypothetical_member": "user",
    "guest": "guest",
    "hypothetical_guest": "guest",
}
# A tuple needing a key of a per-item sharing dimension (see
# ``lodge_access_dimension_is_system``) admits only the people the item was shared with.
_PERSONALLY_SHARED = (
    "EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(t.scope_requirements, '[]'::jsonb)) r "
    "JOIN access_dimensions d ON d.id = (r->>'dimension_id')::uuid "
    "WHERE lodge_access_local_key(d.key) LIKE 'sharing\\_%')"
)


def hypothetical_facts(
    session: Session, project_id: uuid.UUID, subject: Subject, principal_id: str
) -> PrincipalFacts:
    """The facts a hypothetical subject would have, built from the subject alone."""
    roles: set[uuid.UUID] = set()
    capabilities: frozenset[str] = frozenset()
    if subject.kind == "hypothetical_member":
        role = session.get(RoleDefinition, subject.role_id) if subject.role_id else None
        groups = group_grants_for_groups_on_project(
            session, project_id=project_id, group_ids=subject.group_ids
        )
        roles = set(groups.role_ids) | ({role.id} if role is not None else set())
        capabilities = groups.capabilities | (
            resolved_capabilities(role) if role is not None else frozenset()
        )
    return PrincipalFacts(
        kind=PRINCIPAL_KINDS[subject.kind],
        principal_id=principal_id,
        roles=frozenset(roles),
        groups=frozenset(subject.group_ids),
        verified_claims=dict(subject.claims),
        linked_records=tuple(
            records_by_id(session, project_id, AssetKind.ENTITY, list(subject.entity_ids))
        ),
        project_roles=frozenset(roles),
        capabilities=capabilities,
    )


def subject_facts(
    session: Session, project_id: uuid.UUID, subject: Subject, principal_id: str
) -> PrincipalFacts | None:
    """The facts a viewed subject is checked with, or None for a real person or guest.

    A hypothetical subject's facts are built from the subject alone; a guest
    who has not signed in yet gets the facts their first sign-in gives them.
    A real person or guest is read from what was applied to them instead.
    """
    if subject.hypothetical:
        return hypothetical_facts(session, project_id, subject, principal_id)
    invited = invited_guest(session, subject)
    if invited is not None:
        return first_sign_in_facts(session, project_id, invited)
    return None


class GrantRules:
    """The project's enabled grant rules, loaded once for any number of facts."""

    def __init__(self, session: Session, project_id: uuid.UUID) -> None:
        self.session = session
        self.project_id = project_id
        self.rules = enabled_grant_rules(session, project_id)
        self.resolver = LookupResolver(session, project_id)

    def held(self, facts: PrincipalFacts) -> PrincipalGrants:
        """Every key, whole dimension and clearance the rules give ``facts``."""
        return _held(
            desired_grants(self.session, self.project_id, facts, self.rules, self.resolver)
        )


def _held(desired: dict[GrantSource, GrantContent]) -> PrincipalGrants:
    keys: set[uuid.UUID] = set()
    dimensions: set[uuid.UUID] = set()
    for held, whole in desired.values():
        keys |= held
        dimensions |= whole
    # Markings are held as keys, the same way the access engine holds them.
    return PrincipalGrants(frozenset(keys), frozenset(dimensions), frozenset(keys))


def _permitted_tuples(
    session: Session, project_id: uuid.UUID, grants: PrincipalGrants
) -> list[uuid.UUID]:
    rows = session.execute(
        text(
            "SELECT t.id, t.scope_requirements, t.markings FROM access_tuples t "
            f"WHERE t.project_id = :project AND NOT {_PERSONALLY_SHARED} ORDER BY t.id"
        ),
        {"project": project_id},
    ).all()
    return [
        tuple_id
        for tuple_id, scopes, markings in rows
        if grants.permits(requirement_from_tuple(scopes or [], list(markings or [])))
    ]


def _within_clearance(
    session: Session, tuples: list[uuid.UUID], clearances: frozenset[uuid.UUID]
) -> list[uuid.UUID]:
    """The tuples whose every marking is in ``clearances``."""
    if not tuples:
        return []
    rows = session.execute(
        text("SELECT id, markings FROM access_tuples WHERE id = ANY(:tuples) ORDER BY id"),
        {"tuples": tuples},
    ).all()
    return [tuple_id for tuple_id, markings in rows if set(markings or []) <= clearances]


def _own_tuples(session: Session, project_id: uuid.UUID, subject: Subject) -> list[uuid.UUID]:
    """The tuples a real person or guest can open, read from their own rows."""
    return list(
        session.execute(
            text(
                "SELECT tuple_id FROM principal_visible_tuples WHERE project_id = :project "
                "AND principal_kind = :kind AND principal_id = :id ORDER BY tuple_id"
            ),
            {
                "project": project_id,
                "kind": PRINCIPAL_KINDS[subject.kind],
                "id": str(subject.subject_id),
            },
        ).scalars()
    )


def clear_rows(session: Session, project_id: uuid.UUID, session_ids: list[uuid.UUID]) -> None:
    if not session_ids:
        return
    session.execute(
        text(
            "DELETE FROM principal_visible_tuples WHERE project_id = :project "
            "AND principal_kind IN ('user', 'guest') AND principal_id = ANY(:ids)"
        ),
        {"project": project_id, "ids": [str(value) for value in session_ids]},
    )


def _finished_sessions(session: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Sessions of the project that ended or expired."""
    return list(
        session.execute(
            text(
                "SELECT id FROM access_view_sessions WHERE project_id = :project "
                "AND (ended_at IS NOT NULL OR expires_at <= now())"
            ),
            {"project": project_id},
        ).scalars()
    )


def prepare_session(session: Session, session_id: uuid.UUID) -> dict[str, Any]:
    """Write a session's visibility under its own id and mark it ready to view."""
    row = session.get(AccessViewSession, session_id)
    if row is None:
        return {"view_as_session_id": str(session_id), "status": "gone"}
    clear_rows(session, row.project_id, _finished_sessions(session, row.project_id))
    if row.ended_at is not None or row.expires_at <= utcnow():
        return {"view_as_session_id": str(row.id), "status": "ended"}
    subject = Subject.of(row)
    rules = GrantRules(session, row.project_id)
    facts = subject_facts(session, row.project_id, subject, str(row.id))
    tuples = (
        _own_tuples(session, row.project_id, subject)
        if facts is None
        else _permitted_tuples(session, row.project_id, rules.held(facts))
    )
    administrator = principal_facts(session, row.project_id, "user", str(row.admin_user_id))
    cleared = _within_clearance(session, tuples, rules.held(administrator).clearances)
    row.withheld = len(tuples) - len(cleared)
    tuples = cleared
    clear_rows(session, row.project_id, [row.id])
    if tuples:
        session.execute(
            text(
                "INSERT INTO principal_visible_tuples "
                "(tenant_id, project_id, principal_kind, principal_id, tuple_id) "
                "SELECT t.tenant_id, t.project_id, :kind, :id, t.id FROM access_tuples t "
                "WHERE t.project_id = :project AND t.id = ANY(:tuples) "
                f"AND NOT {_PERSONALLY_SHARED}"
            ),
            {
                "kind": PRINCIPAL_KINDS[subject.kind],
                "id": str(row.id),
                "project": row.project_id,
                "tuples": tuples,
            },
        )
    row.status = "ready"
    session.add(row)
    return {"view_as_session_id": str(row.id), "status": "ready"}


def end_session(session: Session, session_id: uuid.UUID) -> dict[str, Any]:
    """Remove an ended session's visibility."""
    row = session.get(AccessViewSession, session_id)
    if row is None:
        return {"view_as_session_id": str(session_id), "status": "gone"}
    clear_rows(session, row.project_id, [row.id, *_finished_sessions(session, row.project_id)])
    return {"view_as_session_id": str(row.id), "status": "ended"}


__all__ = [
    "GrantRules",
    "end_session",
    "hypothetical_facts",
    "prepare_session",
    "subject_facts",
]
