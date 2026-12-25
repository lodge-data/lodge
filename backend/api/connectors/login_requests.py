"""Routes for asking a teammate to put sources on their own login.

Asking, listing teammates and withdrawing an ask take what Switch login takes:
content-write on the project plus its IRB and export-control policies. The
teammate answering needs only to open the project's connections; the switch
then re-checks the asker's authority (``login_request_flow.fulfill``).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.connectors import login_request_flow as flow
from backend.api.connectors.login_request_listing import list_open
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.owner_scope import owner_main_scope

router = APIRouter(prefix="/login-requests")


class LoginRequestCreate(BaseModel):
    project_id: uuid.UUID
    recipient_user_id: uuid.UUID
    connector_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class LoginRequestFulfill(BaseModel):
    account_id: uuid.UUID
    #: Use the login even though it can do less (named in the 409 detail).
    accept_reduced_access: bool = False


@router.get("")
def list_login_requests(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    user_id = parse_actor(user)
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="connector.read")
        can_edit = has_capability(session, project_id, user, "asset.write.content")
        return list_open(session, user_id=user_id, project_id=project_id, can_edit=can_edit)


@router.get("/teammates")
def list_login_request_teammates(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> list[dict]:
    user_id = parse_actor(user)
    with get_session() as session:
        verify_project_access(session, project_id, user)
        verify_project_capability(
            session, project_id, user, "asset.write.content", detail="Connector not found"
        )
        return flow.teammates(session, project_id, user_id)


@router.post("")
def create_login_requests(
    body: LoginRequestCreate,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    user_id = parse_actor(user)
    with get_session() as session:
        verify_project_access(session, body.project_id, user)
        verify_project_capability(
            session, body.project_id, user, "asset.write.content", detail="Connector not found"
        )
        verify_project_irb_active(
            session, body.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, body.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        # The body names the project, so the branch middleware cannot check a
        # selected branch against it: a branch of another project reads Main.
        with owner_main_scope(body.project_id, session):
            rows = flow.create_requests(
                session,
                asker_id=user_id,
                project_id=body.project_id,
                connector_ids=body.connector_ids,
                recipient_id=body.recipient_user_id,
            )
        session.commit()
        return {"request_ids": [str(row.id) for row in rows]}


@router.post("/{request_id}/fulfill")
def fulfill_login_request(
    request_id: uuid.UUID,
    body: LoginRequestFulfill,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    user_id = parse_actor(user)
    with get_session() as session:
        row = flow.find_request(session, request_id)
        flow.require_recipient(row, user_id)
        verify_project_access(session, row.project_id, user, capability="connector.read")
        # The switch lands on this project's Main, or its checked-out branch;
        # never on a branch of another project named by the header.
        with owner_main_scope(row.project_id, session):
            result = flow.fulfill(
                session,
                row,
                recipient=user,
                account_id=body.account_id,
                accept_reduced_access=body.accept_reduced_access,
            )
        session.commit()
        return result


@router.post("/{request_id}/decline")
def decline_login_request(
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    user_id = parse_actor(user)
    with get_session() as session:
        row = flow.find_request(session, request_id)
        flow.require_recipient(row, user_id)
        verify_project_access(session, row.project_id, user, capability="connector.read")
        with owner_main_scope(row.project_id, session):
            flow.decline(session, row, recipient_id=user_id)
        session.commit()
        return {"status": "declined"}


@router.post("/{request_id}/cancel")
def cancel_login_request(
    request_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    parse_actor(user)
    with get_session() as session:
        row = flow.find_request(session, request_id)
        verify_project_access(session, row.project_id, user, detail="Request not found")
        verify_project_capability(
            session, row.project_id, user, "asset.write.content", detail="Request not found"
        )
        verify_project_irb_active(
            session, row.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, row.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        flow.cancel(session, row)
        session.commit()
        return {"status": "cancelled"}


__all__ = ["router"]
