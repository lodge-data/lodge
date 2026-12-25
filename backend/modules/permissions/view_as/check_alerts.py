"""Tell the people who check access when a persona check finds something new.

One in-app notification per new problem, addressed directly to everyone
in the project's tenant who holds ``access.check`` and can open the project.
The notification names personas and counts only; which records are involved
is on the Checks screen, behind the same capability.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.access.view_as import AccessCheckState
from backend.models.communications.notifications import notification_event_fields
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event
from backend.modules.notifications.access import RecipientAccess
from backend.modules.notifications.dispatch import persist_person_owned_notifications

ALERT_VERB = "access.check_failed"


def _recipients(session: Session, project: Project) -> list[uuid.UUID]:
    candidates = session.exec(
        select(User).where(
            col(User.is_active).is_(True),
            or_(col(User.tenant_id).is_(None), col(User.tenant_id) == project.tenant_id),
        )
    ).all()
    recipients = []
    for user in candidates:
        access = RecipientAccess(session, user.id)
        if (
            access.checks_access(project.tenant_id)
            and access.project_authority(project.id) is not None
        ):
            recipients.append(user.id)
    return sorted(recipients, key=str)


def _label(group: str) -> str:
    """``entity:Athlete`` reads as "Athlete"; another kind reads as its own name."""
    kind, _, entity_type = group.partition(":")
    return entity_type or kind.replace("_", " ")


def problems(result: dict[str, Any]) -> set[tuple[str, str, str]]:
    """Each distinct problem as (persona, kind of record, what is wrong), ignoring counts.

    Counts move as records are added, synced or held for review; the problem
    is the same one until a persona starts or stops being wrong about a kind.
    """
    found = {
        (item["persona_id"], item["group"], f"expects {item.get('expect')}")
        for item in result.get("violations", [])
    }
    for item in result.get("drift", []):
        for direction in ("gained", "lost"):
            if item.get(direction):
                found.add((item["persona_id"], item["group"], direction))
    return found


def alert_key(result: dict[str, Any]) -> str | None:
    """sha256 of the distinct problems, or None when there are none."""
    found = problems(result)
    if not found:
        return None
    return hashlib.sha256(json.dumps(sorted(found)).encode()).hexdigest()


def _count(value: Any) -> int:
    return len(value) if isinstance(value, list) else int(value or 0)


def _broken(persona: str, label: str, item: dict[str, Any]) -> str:
    expect = item.get("expect")
    if expect == "none":
        return f"{persona} can open {label} records they should not."
    if expect == "all":
        return f"{persona} cannot open every {label} record they should."
    if expect == "at_most":
        return f"{persona} can open more than {item.get('max')} {label} records."
    return f"{persona} cannot open any {label} records but should."


def summary(result: dict[str, Any]) -> tuple[str, str]:
    """A title and plain sentences naming who can open what they should not, or no longer."""
    lines: list[str] = []
    people: list[str] = []
    for item in result.get("violations", []):
        people.append(item["persona"])
        lines.append(_broken(item["persona"], _label(item["group"]), item))
    for item in result.get("drift", []):
        people.append(item["persona"])
        changes = []
        if gained := _count(item.get("gained")):
            changes.append(f"{gained} more")
        if lost := _count(item.get("lost")):
            changes.append(f"{lost} fewer")
        lines.append(
            f"{item['persona']} now sees {' and '.join(changes)} "
            f"{_label(item['group'])} records than last approved."
        )
    who = sorted(set(people))
    title = (
        f"Access changed for {who[0]}" if len(who) == 1 else f"Access changed for {len(who)} people"
    )
    return title, " ".join(lines) + " Review it on the Checks page."


def alert_if_new(
    session: Session, state: AccessCheckState, previous: dict[str, Any] | None = None
) -> None:
    """Notify when a new problem appears; changing counts of a known one stay quiet.

    ``previous`` is the result this check replaced. A check that finds only
    problems already alerted on, or fewer of them, records that and stays
    quiet. A problem that went away and comes back alerts again.
    """
    key = alert_key(state.result)
    if key is None:
        state.alerted_fingerprint = None
        return
    if key == state.alerted_fingerprint:
        return
    if (
        previous is not None
        and state.alerted_fingerprint is not None
        and state.alerted_fingerprint == alert_key(previous)
        and problems(state.result) <= problems(previous)
    ):
        state.alerted_fingerprint = key
        return
    project = session.get(Project, state.project_id)
    assert project is not None
    title, message = summary(state.result)
    event = build_domain_event(
        verb=ALERT_VERB,
        tenant_id=project.tenant_id,
        project_id=project.id,
        payload={
            "title": title,
            "message": message,
            "severity": "error",
            "fingerprint": state.fingerprint,
            "violations": len(state.result.get("violations", [])),
            "drifted": len(state.result.get("drift", [])),
        },
    )
    session.add(event)
    session.flush()
    persist_person_owned_notifications(
        session,
        [
            {
                **notification_event_fields(event),
                "id": uuid.uuid4(),
                "user_id": user_id,
                "delivery": "in_app",
            }
            for user_id in _recipients(session, project)
        ],
    )
    state.alerted_fingerprint = key


__all__ = ["ALERT_VERB", "alert_if_new", "alert_key", "problems", "summary"]
