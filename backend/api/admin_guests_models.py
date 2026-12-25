"""Request bodies and the read model of the guest administration routes."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from backend.models.access.guests import (
    Guest,
    GuestConsent,
    GuestGuardianship,
    PrincipalRecordLink,
)
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.guests import links
from backend.modules.guests.app_grants import granted_app_ids
from backend.modules.guests.passwords import password_is_set
from backend.modules.public_apps import live_publication
from backend.modules.public_apps.access import ACCESS_GUEST_LINK


class GuestInvite(BaseModel):
    model_config = {"extra": "forbid"}

    email: str = Field(max_length=320)
    display_name: str = Field(default="", max_length=200)
    is_minor: bool = False
    #: A hosted app in ``guest_link`` mode to email the first sign-in link for.
    send_link_app_id: uuid.UUID | None = None


class GuestAppGrantBody(BaseModel):
    model_config = {"extra": "forbid"}

    app_workspace_id: uuid.UUID
    #: Also email the guest a sign-in link for the app.
    send_link: bool = False


class GuestUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    display_name: str | None = Field(default=None, max_length=200)
    is_minor: bool | None = None


class SuspendBody(BaseModel):
    model_config = {"extra": "forbid"}

    reason: str | None = Field(default=None, max_length=500)


class SendLinkBody(BaseModel):
    model_config = {"extra": "forbid"}

    app_workspace_id: uuid.UUID


class LinkBody(BaseModel):
    model_config = {"extra": "forbid"}

    project_id: uuid.UUID
    entity_id: uuid.UUID
    #: The email that ties the person to the record; defaults to the guest's own.
    identifier: str | None = Field(default=None, max_length=320)
    #: Staff vouch for the match, so it counts before the guest proves the address.
    attest: bool = False


class GuardianBody(BaseModel):
    model_config = {"extra": "forbid"}

    guardian_guest_id: uuid.UUID
    relationship: Literal["parent", "guardian", "other"]


class ConsentBody(BaseModel):
    model_config = {"extra": "forbid"}

    evidence: str = Field(min_length=1, max_length=2000)


def granted_apps(session: Session, guest_id: uuid.UUID) -> list[dict[str, Any]]:
    """The apps the guest was granted, and whether each can be signed in to now.

    An app stops being available when it is unpublished, archived or no longer
    signs guests in by emailed link; the grant stays, so the guest gets it back
    when the app does.
    """

    ids = granted_app_ids(session, guest_id)
    if not ids:
        return []
    workspaces = {
        row.id: row
        for row in session.exec(select(AppWorkspace).where(col(AppWorkspace.id).in_(ids)))
    }
    modes = dict(
        session.exec(
            select(PublicAppAccessPolicy.app_workspace_id, PublicAppAccessPolicy.mode).where(
                col(PublicAppAccessPolicy.app_workspace_id).in_(ids)
            )
        ).all()
    )
    apps = []
    for app_id in ids:
        workspace = workspaces.get(app_id)
        if workspace is None:
            continue
        apps.append(
            {
                "id": str(app_id),
                "name": workspace.name,
                "project_id": str(workspace.project_id),
                "available": workspace.archived_at is None
                and modes.get(app_id) == ACCESS_GUEST_LINK
                and live_publication(session, app_id) is not None,
            }
        )
    return apps


def read_guest(session: Session, guest: Guest) -> dict[str, Any]:
    link_rows = links.links_for(session, guest.id)
    names = {
        row.id: (row.canonical_name, row.entity_type)
        for row in session.exec(
            select(Entity).where(col(Entity.id).in_([link.entity_id for link in link_rows]))
        )
    }
    guardianships = session.exec(
        select(GuestGuardianship).where(
            (col(GuestGuardianship.minor_guest_id) == guest.id)
            | (col(GuestGuardianship.guardian_guest_id) == guest.id)
        )
    ).all()
    related = {
        row.id: row
        for row in session.exec(
            select(Guest).where(
                col(Guest.id).in_(
                    {g.minor_guest_id for g in guardianships}
                    | {g.guardian_guest_id for g in guardianships}
                )
            )
        )
    }
    consent_rows = session.exec(
        select(GuestConsent)
        .where(col(GuestConsent.guest_id) == guest.id)
        .order_by(col(GuestConsent.granted_at).desc())
    ).all()
    return {
        "id": str(guest.id),
        "email": guest.email,
        "display_name": guest.display_name,
        "status": guest.status,
        "created_via": guest.created_via,
        "is_minor": guest.is_minor,
        "created_at": guest.created_at,
        "last_sign_in_at": guest.last_sign_in_at,
        "suspended_at": guest.suspended_at,
        "suspended_reason": guest.suspended_reason,
        "password_set": password_is_set(session, guest.id),
        "apps": granted_apps(session, guest.id),
        "consent_active": any(item.revoked_at is None for item in consent_rows),
        "links": [
            {
                "id": str(link.id),
                "project_id": str(link.project_id),
                "entity_id": str(link.entity_id),
                "entity_name": names.get(link.entity_id, (None, None))[0],
                "entity_type": names.get(link.entity_id, (None, None))[1],
                "identifier": link.identifier_value,
                "status": link.status,
                "verified_by": link.verified_by,
                "verified_at": link.verified_at,
            }
            for link in link_rows
        ],
        "guardianships": [
            {
                "id": str(item.id),
                "relationship": item.relationship,
                "role": "guardian" if item.guardian_guest_id == guest.id else "minor",
                "other_guest_id": str(
                    item.minor_guest_id
                    if item.guardian_guest_id == guest.id
                    else item.guardian_guest_id
                ),
                "other_name": related[
                    item.minor_guest_id
                    if item.guardian_guest_id == guest.id
                    else item.guardian_guest_id
                ].display_name,
            }
            for item in guardianships
        ],
        "consents": [
            {
                "id": str(item.id),
                "statement": item.statement,
                "granted_by_identity": item.granted_by_identity,
                "revoked_by_identity": item.revoked_by_identity,
                "granted_at": item.granted_at,
                "granted_by_guest_id": str(item.granted_by_guest_id)
                if item.granted_by_guest_id
                else None,
                "granted_by_user_id": str(item.granted_by_user_id)
                if item.granted_by_user_id
                else None,
                "evidence": item.evidence,
                "revoked_at": item.revoked_at,
            }
            for item in consent_rows
        ],
    }


def project_links_for_guests(
    session: Session, project_id: uuid.UUID, guest_ids: list[uuid.UUID]
) -> dict[str, list[dict[str, Any]]]:
    """Batched project-scoped record links for the guest list response."""
    if not guest_ids:
        return {}
    str_ids = [str(gid) for gid in guest_ids]
    link_rows = session.exec(
        select(PrincipalRecordLink)
        .where(
            col(PrincipalRecordLink.principal_kind) == "guest",
            col(PrincipalRecordLink.principal_id).in_(str_ids),
            col(PrincipalRecordLink.project_id) == project_id,
        )
        .order_by(col(PrincipalRecordLink.created_at))
    ).all()
    entity_ids = list({link.entity_id for link in link_rows})
    names = (
        {
            row.id: (row.canonical_name, row.entity_type)
            for row in session.exec(select(Entity).where(col(Entity.id).in_(entity_ids)))
        }
        if entity_ids
        else {}
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for link in link_rows:
        entity_name, entity_type = names.get(link.entity_id, (None, None))
        grouped.setdefault(link.principal_id, []).append(
            {
                "id": str(link.id),
                "entity_id": str(link.entity_id),
                "entity_name": entity_name,
                "entity_type": entity_type,
                "status": link.status,
            }
        )
    return grouped


__all__ = [
    "ConsentBody",
    "GuardianBody",
    "GuestInvite",
    "GuestUpdate",
    "LinkBody",
    "project_links_for_guests",
    "SendLinkBody",
    "SuspendBody",
    "read_guest",
]
