"""System-admin setup of Lodge-funded SMS for one tenant."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlmodel import select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.connectors.providers.twilio.senders import (
    LodgeTwilioCredential,
    lodge_credential_status,
    save_lodge_credential,
)
from backend.core.ops.audit_log import record_event
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.policy import SMSFundingPolicy
from backend.modules.metering.sms_funding import sms_funding_policy, sms_funding_status
from backend.modules.tenants.settings import parse_settings, update_settings

router = APIRouter(prefix="/admin/tenants", tags=["admin", "tenant-config"])


class SMSFundingSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: None turns Lodge-funded SMS off; the tenant keeps its own Twilio accounts.
    policy: SMSFundingPolicy | None
    credential: LodgeTwilioCredential | None = None


def _tenant(session, tenant_id, *, lock=False):
    query = select(Tenant).where(Tenant.id == tenant_id, Tenant.deleted_at.is_(None))
    tenant = session.exec(query.with_for_update() if lock else query).first()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


def _view(session, tenant_id):
    policy = sms_funding_policy(session, tenant_id, allow_inactive=True)
    return {
        "policy": policy.model_dump() if policy else None,
        "usage": sms_funding_status(session, tenant_id),
        "credential": lodge_credential_status(session, tenant_id),
    }


@router.get("/{tenant_id}/sms-funding")
def get_tenant_sms_funding(tenant_id: uuid.UUID, _user: AuthUser = Depends(require_system_admin)):
    with get_session() as session:
        _tenant(session, tenant_id)
        return _view(session, tenant_id)


@router.put("/{tenant_id}/sms-funding")
def put_tenant_sms_funding(
    tenant_id: uuid.UUID, body: SMSFundingSetup, user: AuthUser = Depends(require_system_admin)
):
    with get_session() as session:
        tenant = _tenant(session, tenant_id, lock=True)
        try:
            with session.begin_nested():
                if body.credential is not None:
                    save_lodge_credential(session, tenant_id, body.credential, user.user_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if body.policy is not None and lodge_credential_status(session, tenant_id) is None:
            raise HTTPException(
                status_code=422,
                detail="Add the organization's Lodge Twilio subaccount before funding its SMS",
            )
        before = parse_settings(tenant.settings_json)
        updated = before.model_copy(update={"sms_funding": body.policy})
        update_settings(session, tenant_id, settings=updated)
        record_event(
            session=session,
            event_type="tenant.sms_funding.updated",
            actor=user,
            target_type="tenant",
            target_id=str(tenant_id),
            required=True,
            details={
                "before": before.sms_funding.model_dump() if before.sms_funding else None,
                "after": body.policy.model_dump() if body.policy else None,
                "credential_changed": body.credential is not None,
            },
        )
        return _view(session, tenant_id)
