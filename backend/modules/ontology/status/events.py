"""Ontology status events and default admin notifications.

This module intentionally uses the existing DomainEvent plus
NotificationSubscription pipeline. Ontology status should show up in the same
admin inbox as every other project event, not in a separate alert system.
"""

from __future__ import annotations

import uuid
from typing import Any, Iterable

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.authz.capabilities import Capability
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event
from backend.modules.notifications.access import DEFAULT_ONTOLOGY_PATTERNS, RecipientAccess
from backend.modules.notifications.dispatch import dispatch_event_now
from backend.modules.notifications.subscriptions import create_subscription
from backend.modules.permissions.recipients import project_principals_with_capability

ONTOLOGY_EVENT_CONTRACT_INCOMPLETE = "ontology.contract_incomplete"
ONTOLOGY_EVENT_RESOLUTION_NEEDS_REVIEW = "ontology.resolution_needs_review"
ONTOLOGY_EVENT_RELATIONSHIPS_BLOCKED = "ontology.relationships_blocked"


ONTOLOGY_ADMIN_VERB_PATTERNS = DEFAULT_ONTOLOGY_PATTERNS


def emit_ontology_status_event(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    verb: str,
    asset_kind: str,
    asset_id: uuid.UUID,
    title: str,
    message: str,
    severity: str,
    payload: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
) -> DomainEvent | None:
    """Emit a project-scoped ontology status event and notify admins.

    Returns ``None`` while the same status fingerprint remains unresolved.
    The source ontology run remains the durable record. An unchanged status
    stays suppressed until the fingerprint changes or a projection succeeds.
    """

    event_payload = {
        "title": title,
        "message": message,
        "severity": severity,
        **dict(payload or {}),
    }
    fingerprint = str(
        event_payload.get("fingerprint")
        or _event_fingerprint(
            verb=verb,
            asset_kind=asset_kind,
            asset_id=asset_id,
            message=message,
            payload=event_payload,
        )
    )
    event_payload["fingerprint"] = fingerprint

    if _recent_duplicate_event_exists(
        session,
        project_id=project_id,
        verb=verb,
        asset_kind=asset_kind,
        asset_id=asset_id,
        fingerprint=fingerprint,
    ):
        return None

    ensure_default_ontology_admin_subscriptions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    event = build_domain_event(
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        verb=verb,
        asset_kind=asset_kind,
        asset_id=asset_id,
        payload=event_payload,
    )
    session.add(event)
    session.flush()
    dispatch_event_now(session, event)
    return event


def ensure_default_ontology_admin_subscriptions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> None:
    """Subscribe project admins to ontology status events by default."""

    for user_id in _project_admin_user_ids(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    ):
        if RecipientAccess(session, user_id).project_authority(project_id) is None:
            continue
        create_subscription(
            session,
            user_id=user_id,
            project_id=project_id,
            delivery="in_app",
            verb_patterns=ONTOLOGY_ADMIN_VERB_PATTERNS,
            tenant_id=tenant_id,
        )


def _project_admin_user_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> set[uuid.UUID]:
    project = session.get(Project, project_id)
    ids: set[uuid.UUID] = set()
    if project is not None:
        ids.add(project.owner_id)

    tenant_filters = []
    if tenant_id is not None:
        tenant_filters.append(or_(col(User.tenant_id) == tenant_id, col(User.tenant_id).is_(None)))
    admin_stmt = select(User.id).where(
        col(User.is_active).is_(True),
        col(User.is_admin).is_(True),
        *tenant_filters,
    )
    ids.update(session.scalars(admin_stmt))

    # Project-scoped recipients, named by the authority that lets someone act on an
    # ontology status problem rather than by the role that currently holds it.
    # Govern grade, so the admitted set is the same one ``role == "admin"`` produced
    # -- but it now also includes admins granted through a GROUP, who were never
    # told, and excludes deactivated accounts, which the tenant-admin branch above
    # already filtered and this one did not.
    ids.update(
        project_principals_with_capability(
            session,
            project_id=project_id,
            capability=Capability.ONTOLOGY_SCHEMA_WRITE,
            # The owner is added unconditionally above, before the tenant filter.
            include_owner=False,
        )
    )
    return ids


def _recent_duplicate_event_exists(
    session: Session,
    *,
    project_id: uuid.UUID,
    verb: str,
    asset_kind: str,
    asset_id: uuid.UUID,
    fingerprint: str,
) -> bool:
    stmt = (
        select(DomainEvent)
        .where(
            DomainEvent.project_id == project_id,
            DomainEvent.verb == verb,
            DomainEvent.asset_kind == asset_kind,
            DomainEvent.asset_id == asset_id,
        )
        .order_by(col(DomainEvent.emitted_at).desc())
        .limit(1)
    )
    previous = session.scalars(stmt).first()
    if previous is None or str((previous.payload or {}).get("fingerprint") or "") != fingerprint:
        return False
    # A successful projection resolves the old blocker. If it recurs, notify
    # again even when the message and configuration fingerprint are identical.
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun

    recovered = session.scalars(
        select(OntologyProjectionRun.id)
        .where(
            OntologyProjectionRun.project_id == project_id,
            OntologyProjectionRun.source_asset_kind == asset_kind,
            OntologyProjectionRun.source_asset_id == asset_id,
            OntologyProjectionRun.status == "completed",
            col(OntologyProjectionRun.completed_at) > previous.emitted_at,
        )
        .limit(1)
    ).first()
    return recovered is None


def _event_fingerprint(
    *,
    verb: str,
    asset_kind: str,
    asset_id: uuid.UUID,
    message: str,
    payload: dict[str, Any],
) -> str:
    stable_items = _stable_payload_items(
        payload,
        keys=(
            "contract_blockers",
            "decision_ids",
            "blocked_by_resolution_decision_ids",
        ),
    )
    return "|".join(
        [
            verb,
            asset_kind,
            str(asset_id),
            message,
            *stable_items,
        ]
    )


def _stable_payload_items(
    payload: dict[str, Any],
    *,
    keys: Iterable[str],
) -> list[str]:
    values: list[str] = []
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        if isinstance(value, list):
            values.append(f"{key}={','.join(sorted(str(item) for item in value))}")
        else:
            values.append(f"{key}={value}")
    return values
