"""What the signed-in web app may send to PostHog, returned on ``/api/auth/analytics``."""

from __future__ import annotations

import uuid

from pydantic import BaseModel
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.presets import PLAN_PRESETS
from backend.modules.tenants.settings import parse_settings

#: Tenant feature flag that turns session replay on or off. Without it,
#: replay follows the tenant's channel: on for self-serve, off for managed.
SESSION_REPLAY_FLAG = "session_replay"


class BrowserAnalytics(BaseModel):
    """``plan`` and ``billing_state`` are the ``tenant`` group properties the
    server also sets, so browser and server events group the same way."""

    enabled: bool
    session_replay: bool = False
    plan: str | None = None
    billing_state: str | None = None
    self_serve: bool = False


DISABLED = BrowserAnalytics(enabled=False)


def browser_analytics(session: Session, tenant_id: uuid.UUID | None) -> BrowserAnalytics:
    """Analytics and replay switches for a user of ``tenant_id``.

    A user with no tenant (a deployment operator) gets analytics without
    replay: there is no customer channel to decide it from.
    """

    if not settings.posthog_enabled:
        return DISABLED
    if tenant_id is None:
        return BrowserAnalytics(enabled=True)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        return DISABLED
    parsed = parse_settings(tenant.settings_json)
    # Starter and Growth are bought online. Every other plan is managed.
    self_serve = tenant.plan in PLAN_PRESETS or (
        session.exec(
            select(SelfServeSignup.id).where(SelfServeSignup.tenant_id == tenant_id).limit(1)
        ).first()
        is not None
    )
    replay = parsed.feature_flags.get(SESSION_REPLAY_FLAG, self_serve)
    return BrowserAnalytics(
        enabled=True,
        session_replay=replay,
        plan=tenant.plan,
        billing_state=tenant.billing_state,
        self_serve=self_serve,
    )


__all__ = ["BrowserAnalytics", "SESSION_REPLAY_FLAG", "browser_analytics"]
