"""Administer the guests of a tenant: outside people who read through published apps.

``/admin/guests`` invites a guest by email, links them to the record that
represents them, adds the guardian of a minor and records consent, sends a
sign-in link, resets a guest's password sign-in, and suspends or removes them.
Every route needs ``tenant.user.manage`` (reading needs ``tenant.user.read``),
and every change is audited. An administrator never receives a guest's sign-in link: it is emailed
to the guest only.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import String, cast, func
from sqlmodel import Session, col, select

from backend.api.admin_guests_models import (
    ConsentBody,
    GuardianBody,
    GuestInvite,
    GuestUpdate,
    LinkBody,
    SendLinkBody,
    SuspendBody,
    project_links_for_guests,
    read_guest,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.ops.audit_log import record_event
from backend.models.access.guests import (
    Guest,
    GuestConsent,
    PrincipalRecordLink,
)
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.guests import admin as guests
from backend.modules.guests import consent as consents
from backend.modules.guests import links
from backend.modules.guests.app_grants import grant_app
from backend.modules.guests.delivery import DeliveryUnavailable, deliver_sign_in_link
from backend.modules.guests.passwords import password_set_for
from backend.modules.guests.sessions import SignInLinkRateLimited
from backend.modules.public_apps import live_publication, publication_link_token
from backend.modules.public_apps.access import ACCESS_GUEST_LINK
from backend.workers.access_governance import kick_access_governance

router = APIRouter(prefix="/admin/guests", tags=["admin", "guests"])
_READ = require_tenant_capability("tenant.user.read", read_tenant_records=True)
_MANAGE = require_tenant_capability("tenant.user.manage", read_tenant_records=True)


def _guest_or_404(session: Session, guest_id: uuid.UUID) -> Guest:
    guest = session.get(Guest, guest_id)
    if guest is None:
        raise HTTPException(status_code=404, detail="Guest not found")
    return guest


def _refuse(exc: Exception, code: int = 400) -> HTTPException:
    return HTTPException(status_code=code, detail=str(exc))


def _audit(session: Session, user: AuthUser, event: str, guest: Guest, **details: Any) -> None:
    record_event(
        session=session,
        event_type=f"guest.{event}",
        actor=user,
        target_type="guest",
        target_id=str(guest.id),
        details=details,
        required=True,
    )


@router.get("")
def list_guests(
    q: str | None = Query(default=None, max_length=200),
    guest_status: str | None = Query(default=None, alias="status"),
    project_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: AuthUser = Depends(_READ),
) -> dict[str, Any]:
    with get_session() as session:
        query = select(Guest)
        if project_id is not None:
            verify_project_capability(
                session, project_id, _user, "project.member.read", detail="Project not found"
            )
            linked_ids = select(PrincipalRecordLink.principal_id).where(
                col(PrincipalRecordLink.principal_kind) == "guest",
                col(PrincipalRecordLink.project_id) == project_id,
            )
            query = query.where(cast(col(Guest.id), String).in_(linked_ids))
        if q:
            pattern = f"%{q.strip().lower()}%"
            query = query.where(
                func.lower(Guest.display_name).like(pattern)
                | func.lower(func.coalesce(Guest.email, "")).like(pattern)
            )
        if guest_status:
            query = query.where(col(Guest.status) == guest_status)
        total = session.exec(select(func.count()).select_from(query.subquery())).one()
        rows = session.exec(
            query.order_by(col(Guest.display_name), col(Guest.id)).offset(offset).limit(limit)
        ).all()
        ids = [row.id for row in rows]
        counts = dict(
            session.exec(
                select(PrincipalRecordLink.principal_id, func.count())
                .where(
                    col(PrincipalRecordLink.principal_kind) == "guest",
                    col(PrincipalRecordLink.principal_id).in_([str(i) for i in ids]),
                    col(PrincipalRecordLink.status) == "verified",
                )
                .group_by(col(PrincipalRecordLink.principal_id))
            ).all()
        )
        project_links = (
            project_links_for_guests(session, project_id, ids) if project_id is not None else {}
        )
        with_password = password_set_for(session, ids)
        consented = set(
            session.exec(
                select(GuestConsent.guest_id).where(
                    col(GuestConsent.guest_id).in_(ids), col(GuestConsent.revoked_at).is_(None)
                )
            ).all()
        )
        return {
            "total": total,
            "items": [
                {
                    "id": str(row.id),
                    "email": row.email,
                    "display_name": row.display_name,
                    "status": row.status,
                    "created_via": row.created_via,
                    "is_minor": row.is_minor,
                    "last_sign_in_at": row.last_sign_in_at,
                    "verified_links": counts.get(str(row.id), 0),
                    "consent_active": row.id in consented,
                    "password_set": row.id in with_password,
                    **(
                        {"project_links": project_links.get(str(row.id), [])}
                        if project_id is not None
                        else {}
                    ),
                }
                for row in rows
            ],
        }


@router.get("/apps")
def list_guest_link_apps(_user: AuthUser = Depends(_READ)) -> list[dict[str, Any]]:
    """The published apps that sign guests in with an emailed link."""

    with get_session() as session:
        rows = session.exec(
            select(AppWorkspace, PublicAppAccessPolicy)
            .join(
                PublicAppAccessPolicy,
                col(PublicAppAccessPolicy.app_workspace_id) == col(AppWorkspace.id),
            )
            .where(
                col(PublicAppAccessPolicy.mode) == ACCESS_GUEST_LINK,
                col(AppWorkspace.archived_at).is_(None),
            )
            .order_by(col(AppWorkspace.name))
        ).all()
        return [
            {
                "id": str(workspace.id),
                "name": workspace.name,
                "project_id": str(workspace.project_id),
            }
            for workspace, _policy in rows
            if live_publication(session, workspace.id) is not None
        ]


@router.get("/{guest_id}")
def get_guest(guest_id: uuid.UUID, _user: AuthUser = Depends(_READ)) -> dict[str, Any]:
    with get_session() as session:
        return read_guest(session, _guest_or_404(session, guest_id))


def _send(session: Session, user: AuthUser, guest: Guest, app_workspace_id: uuid.UUID) -> None:
    workspace = session.get(AppWorkspace, app_workspace_id)
    publication = live_publication(session, app_workspace_id) if workspace else None
    policy = session.exec(
        select(PublicAppAccessPolicy).where(
            col(PublicAppAccessPolicy.app_workspace_id) == app_workspace_id
        )
    ).first()
    token = publication_link_token(publication) if publication is not None else None
    if workspace is None or token is None or policy is None or policy.mode != ACCESS_GUEST_LINK:
        raise HTTPException(
            status_code=409,
            detail="That app is not published for sign-in by emailed link.",
        )
    # Inviting a guest to an app is what gives them the app.
    if grant_app(
        session, guest=guest, app_workspace_id=app_workspace_id, granted_by=parse_actor(user)
    ):
        _audit(session, user, "app_granted", guest, app_workspace_id=str(app_workspace_id))
    try:
        deliver_sign_in_link(
            session,
            guest=guest,
            app_workspace_id=app_workspace_id,
            publication_token=token,
            app_name=workspace.name,
            tenant_id=guest.tenant_id,
            requested_by=str(user.user_id),
        )
    except SignInLinkRateLimited as exc:
        raise HTTPException(
            status_code=429, detail="This person was sent too many links this hour."
        ) from exc
    except DeliveryUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except EmailDeliveryError as exc:
        raise HTTPException(status_code=502, detail=f"The email could not be sent: {exc}") from exc


@router.post("", status_code=status.HTTP_201_CREATED)
def invite_guest(body: GuestInvite, user: AuthUser = Depends(_MANAGE)) -> dict[str, Any]:
    with get_session() as session:
        try:
            guest = guests.invite_guest(
                session,
                email=body.email,
                display_name=body.display_name,
                is_minor=body.is_minor,
                created_by=parse_actor(user),
            )
        except guests.GuestError as exc:
            raise _refuse(exc, 409 if "exists" in str(exc) else 400) from exc
        if body.send_link_app_id is not None:
            _send(session, user, guest, body.send_link_app_id)
        _audit(session, user, "invited", guest, is_minor=guest.is_minor)
        session.commit()
        return read_guest(session, guest)


@router.patch("/{guest_id}")
def update_guest(
    guest_id: uuid.UUID, body: GuestUpdate, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        try:
            guests.update_guest(
                session, guest, display_name=body.display_name, is_minor=body.is_minor
            )
        except guests.GuestError as exc:
            raise _refuse(exc) from exc
        _audit(session, user, "updated", guest, is_minor=guest.is_minor)
        session.commit()
        return read_guest(session, guest)


@router.post("/{guest_id}/suspend")
def suspend_guest(
    guest_id: uuid.UUID, body: SuspendBody, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        ended = guests.suspend_guest(session, guest, by=parse_actor(user), reason=body.reason)
        _audit(session, user, "suspended", guest, reason=body.reason, sessions_ended=ended)
        session.commit()
        return read_guest(session, guest)


@router.post("/{guest_id}/reinstate")
def reinstate_guest(guest_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        try:
            guests.reinstate_guest(session, guest)
        except guests.GuestError as exc:
            raise _refuse(exc, 409) from exc
        _audit(session, user, "reinstated", guest)
        session.commit()
        # Reinstating queues the guest's grants again (migration 0930).
        kick_access_governance()
        return read_guest(session, guest)


@router.post("/{guest_id}/sign-out")
def sign_out_guest(guest_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)) -> dict[str, Any]:
    """End every session of the guest, so they must ask for a new sign-in link."""

    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        ended = guests.sign_out_everywhere(session, guest)
        _audit(session, user, "signed_out", guest, sessions_ended=ended)
        session.commit()
        return read_guest(session, guest)


@router.post("/{guest_id}/reset-sign-in")
def reset_guest_sign_in(guest_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)) -> dict[str, Any]:
    """Clear the guest's password and authenticator and end every session.

    The guest signs in next by an emailed link or Google, and may then choose a
    new password.
    """

    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        had_password, ended = guests.reset_sign_in(session, guest)
        _audit(
            session,
            user,
            "sign_in_reset",
            guest,
            had_password=had_password,
            sessions_ended=ended,
        )
        session.commit()
        return read_guest(session, guest)


@router.delete("/{guest_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_guest(guest_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)) -> None:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        _audit(session, user, "removed", guest, email=guest.email)
        guests.remove_guest(session, guest)
        session.commit()


@router.post("/{guest_id}/sign-in-link", status_code=status.HTTP_202_ACCEPTED)
def send_sign_in_link(
    guest_id: uuid.UUID, body: SendLinkBody, user: AuthUser = Depends(_MANAGE)
) -> dict[str, str]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        if guest.status == "suspended":
            raise HTTPException(status_code=409, detail="This guest is suspended.")
        _send(session, user, guest, body.app_workspace_id)
        session.commit()
    return {"status": "sent"}


@router.post("/{guest_id}/links", status_code=status.HTTP_201_CREATED)
def link_record(
    guest_id: uuid.UUID, body: LinkBody, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        # Linking decides whose data the guest's grant rules follow, so the
        # administrator must be able to read the record they are linking.
        verify_project_capability(
            session, body.project_id, user, "ontology.data.read", detail="Project not found"
        )
        entity = session.get(Entity, body.entity_id)
        if (
            entity is None
            or entity.project_id != body.project_id
            or not is_main_owned(entity, session)
            or entity.archived_at is not None
        ):
            raise HTTPException(status_code=404, detail="Record not found in that project")
        try:
            link = links.link_guest_to_record(
                session,
                guest=guest,
                project_id=body.project_id,
                entity_id=body.entity_id,
                identifier=body.identifier,
                linked_by=parse_actor(user),
                attest=body.attest,
            )
        except links.LinkError as exc:
            raise _refuse(exc, 409 if "already" in str(exc) else 400) from exc
        _audit(
            session,
            user,
            "linked",
            guest,
            entity_id=str(entity.id),
            project_id=str(body.project_id),
            status=link.status,
            verified_by=link.verified_by,
        )
        session.commit()
        return read_guest(session, guest)


@router.delete("/{guest_id}/links/{link_id}")
def unlink_record(
    guest_id: uuid.UUID, link_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        try:
            links.unlink(session, guest=guest, link_id=link_id)
        except links.LinkError as exc:
            raise _refuse(exc, 404) from exc
        _audit(session, user, "unlinked", guest, link_id=str(link_id))
        session.commit()
        return read_guest(session, guest)


@router.post("/{guest_id}/guardians", status_code=status.HTTP_201_CREATED)
def add_guardian(
    guest_id: uuid.UUID, body: GuardianBody, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        minor = _guest_or_404(session, guest_id)
        guardian = _guest_or_404(session, body.guardian_guest_id)
        try:
            guests.add_guardian(
                session,
                minor=minor,
                guardian=guardian,
                relationship=body.relationship,
                created_by=parse_actor(user),
            )
        except guests.GuestError as exc:
            raise _refuse(exc, 409 if "already" in str(exc) else 400) from exc
        _audit(
            session,
            user,
            "guardian_added",
            minor,
            guardian_guest_id=str(guardian.id),
            relationship=body.relationship,
        )
        session.commit()
        return read_guest(session, minor)


@router.delete("/{guest_id}/guardians/{guardianship_id}")
def remove_guardian(
    guest_id: uuid.UUID, guardianship_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        try:
            guests.remove_guardian(session, guest, guardianship_id)
        except guests.GuestError as exc:
            raise _refuse(exc, 404) from exc
        _audit(session, user, "guardian_removed", guest, guardianship_id=str(guardianship_id))
        session.commit()
        return read_guest(session, guest)


@router.post("/{guest_id}/consents", status_code=status.HTTP_201_CREATED)
def record_consent(
    guest_id: uuid.UUID, body: ConsentBody, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    """Record a consent given outside the app, naming the evidence."""

    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        try:
            row = consents.record_staff_consent(
                session, minor_id=guest.id, staff_user_id=parse_actor(user), evidence=body.evidence
            )
        except consents.ConsentError as exc:
            raise _refuse(exc) from exc
        _audit(session, user, "consent_recorded", guest, consent_id=str(row.id), by="staff")
        session.commit()
        return read_guest(session, guest)


@router.post("/{guest_id}/consents/{consent_id}/revoke")
def revoke_consent(
    guest_id: uuid.UUID, consent_id: uuid.UUID, user: AuthUser = Depends(_MANAGE)
) -> dict[str, Any]:
    with get_session() as session:
        guest = _guest_or_404(session, guest_id)
        row = session.get(GuestConsent, consent_id)
        if row is None or row.guest_id != guest.id:
            raise HTTPException(status_code=404, detail="Consent not found")
        try:
            consents.revoke_consent(session, consent_id=consent_id, by_user=parse_actor(user))
        except consents.ConsentError as exc:
            raise _refuse(exc, 409) from exc
        _audit(session, user, "consent_revoked", guest, consent_id=str(consent_id), by="staff")
        session.commit()
        return read_guest(session, guest)


__all__ = ["router"]
