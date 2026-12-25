"""The user, project and concurrent-job limits a self-serve plan puts in force.

``apply_plan`` writes a plan's ``max_users`` and ``max_projects`` into the
organization's settings and its job ceiling into ``resources``. The existing
capacity checks (``backend.modules.tenants.limits``) and job admission
(``backend.modules.metering.resources``) enforce them. This module turns a
refusal into the answer a self-serve organization gets, a 402 that names the
limit and links to Billing & Usage, and reports usage against each limit for
the billing page.

A funded or enterprise organization (``plan == "enterprise"``) keeps the
plain 403 it always had: its caps are set by contract, not by a plan it can
change itself.

A plan change never deletes anything. An organization above a lower plan's
limit keeps every user and project it has. It only cannot add more until it
is back under the limit or on a larger plan.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.models.tenants.tenants import MICROSOFT_MARKETPLACE, Tenant
from backend.modules.metering.presets import PLAN_PRESETS
from backend.modules.metering.resources import active_batch_jobs, policy_from_settings
from backend.modules.metering.write_gate import BILLING_PAGE, FreeResource, free_limit_refusal
from backend.modules.tenants.limits import (
    TenantLimitExceededError,
    tenant_project_count,
    tenant_user_count,
)
from backend.modules.tenants.settings import get_effective_tenant_quota

#: The error code and noun of each plan limit a self-serve organization can reach.
LIMITS: dict[str, tuple[str, FreeResource]] = {
    "max_users": ("user_limit_reached", "users"),
    "max_projects": ("project_limit_reached", "projects"),
}


def is_self_serve(tenant: Tenant | None) -> bool:
    """Whether the organization's limits come from a self-serve plan it can change."""
    return tenant is not None and tenant.plan in PLAN_PRESETS


def _plan_phrase(tenant: Tenant) -> str:
    return f"{PLAN_PRESETS[tenant.plan].name} plan"


def _next_step(tenant: Tenant, more: str) -> str:
    """What lifts the limit, ending in ``more`` ("add more", "run more at once").

    Past Growth is Enterprise. A plan bought through Microsoft Marketplace
    changes in the Azure portal.
    """
    if tenant.marketplace == MICROSOFT_MARKETPLACE:
        # The plan is bought in Azure, so it changes there, not in Lodge.
        if tenant.plan == "growth":
            return f"Contact us about Enterprise to {more}."
        return f"An administrator can change the plan to Growth in the Azure portal to {more}."
    if tenant.plan == "growth":
        return f"Contact us about Enterprise to {more}."
    return f"An administrator can upgrade to Growth in Billing & Usage to {more}."


def limit_message(tenant: Tenant, quota_key: str, *, limit: int, current: int) -> str:
    _code, noun = LIMITS[quota_key]
    return (
        f"This organization's {_plan_phrase(tenant)} includes {limit} {noun} "
        f"and it has {current}. {_next_step(tenant, 'add more')}"
    )


def limit_refusal(
    session: Session, tenant_id: uuid.UUID | None, exc: TenantLimitExceededError
) -> HTTPException:
    """The HTTP answer to a refused user or project addition.

    A self-serve organization at its plan's user or project limit gets a 402
    with a stable ``code``, the limit, the current count and the billing page.
    On Free and during a cardless Growth trial the code is
    ``free_limit_reached`` with the resource it names. Anything else (a
    contract cap, the deployment cap) keeps the 403.
    """
    tenant = session.get(Tenant, tenant_id) if tenant_id is not None else None
    if exc.quota_key not in LIMITS or tenant is None or not is_self_serve(tenant):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if tenant.plan == "free" or tenant.on_growth_trial:
        return free_limit_refusal(
            LIMITS[exc.quota_key][1],
            trial=tenant.on_growth_trial,
            plan=tenant.plan,
            limit=exc.limit,
            current=exc.current,
        )
    return HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail={
            "code": LIMITS[exc.quota_key][0],
            "message": limit_message(tenant, exc.quota_key, limit=exc.limit, current=exc.current),
            "plan": tenant.plan,
            "limit": exc.limit,
            "current": exc.current,
            "billing_url": BILLING_PAGE,
        },
    )


def job_slot_wait_message(session: Session, tenant_id: uuid.UUID | None) -> str | None:
    """Why a self-serve organization's job waits for a slot, or None when not self-serve.

    Jobs past the plan's concurrent-job limit are deferred, never dropped, so
    the message says the work starts on its own and what runs more at once.
    """
    tenant = session.get(Tenant, tenant_id) if tenant_id is not None else None
    if tenant is None or not is_self_serve(tenant):
        return None
    job_limit = _job_limit(tenant)
    if job_limit is None:
        return None
    if tenant.plan == "free":
        jobs = "1 job" if job_limit == 1 else f"{job_limit} jobs"
        return (
            f"Your free workspace runs {jobs} at a time, so this one starts when "
            "another finishes. Upgrade in Billing & Usage to run more at once."
        )
    if tenant.on_growth_trial:
        return (
            f"Your Growth trial runs {job_limit} jobs at a time, so this one starts when "
            "another finishes."
        )
    return (
        f"This organization's {_plan_phrase(tenant)} runs {job_limit} jobs "
        f"at once, so this one starts when another finishes. "
        f"{_next_step(tenant, 'run more at once')}"
    )


def _job_limit(tenant: Tenant) -> int | None:
    """The plan's concurrent-job ceiling from ``resources``; None is unlimited."""
    policy = policy_from_settings((tenant.settings_json or {}).get("resources"))
    return policy.max_concurrent_jobs if policy is not None else None


def _usage(session: Session, tenant: Tenant, quota_key: str, used: int) -> dict[str, Any]:
    limit = get_effective_tenant_quota(session, tenant.id, quota_key, default_on_error=0)
    return {"used": used, "limit": limit}


def plan_limits(session: Session, tenant: Tenant) -> dict[str, Any]:
    """Usage against each plan limit, for the billing page. ``limit`` None is unlimited."""
    return {
        "users": _usage(session, tenant, "max_users", tenant_user_count(session, tenant.id)),
        "projects": _usage(
            session, tenant, "max_projects", tenant_project_count(session, tenant.id)
        ),
        "concurrent_jobs": {
            "used": active_batch_jobs(session, tenant.id),
            "limit": _job_limit(tenant),
        },
    }
