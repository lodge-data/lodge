"""Typed emitters for every server-side analytics event.

Call these, not :func:`backend.modules.analytics.client.capture`, so each event
keeps one shape. Every emitter takes keyword arguments only and accepts an
optional ``session``: when given, the event is sent after that session commits
and dropped if it rolls back. Pass it whenever the event describes work in an
open transaction.

All emitters are no-ops while analytics is off.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from backend.modules.analytics import client
from backend.modules.analytics.milestones import claim_milestone
from backend.modules.analytics.properties import (
    AnalyticsPropertyError,
    clean_distinct_id,
    clean_value,
)

logger = logging.getLogger(__name__)


def _emit(session: Session | None, send: Callable[[], None]) -> None:
    """Send now, or after ``session`` commits. Never raises into the caller.

    The callers include billing writes: an analytics failure must not abort
    or roll back the work it describes.
    """

    try:
        if not client.is_active():
            return
        if session is None:
            send()
        else:
            client.after_commit(session, send)
    except Exception:  # noqa: BLE001 -- analytics never breaks the product path
        logger.warning("Analytics emit failed", exc_info=True)


def _capture(
    session: Session | None,
    event: str,
    *,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None = None,
    **properties: Any,
) -> None:
    _emit(
        session,
        lambda: client.capture(event, tenant_id=tenant_id, user_id=user_id, properties=properties),
    )


def _milestone(
    event: str,
    *,
    tenant_id: uuid.UUID | None,
    subject_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    **properties: Any,
) -> None:
    """Send ``event`` the first time the subject (default: tenant) reaches it."""

    if tenant_id is None or not client.is_active():
        return
    if claim_milestone(tenant_id=tenant_id, subject_id=subject_id or tenant_id, milestone=event):
        client.capture(event, tenant_id=tenant_id, user_id=user_id, properties=properties)


# Signup funnel ---------------------------------------------------------------


def signup_visitor_id(*, signup_id: uuid.UUID, anonymous_id: str | None) -> str:
    """The browser's anonymous id when the landing page sent one, else the signup id."""

    if anonymous_id:
        try:
            return clean_distinct_id(anonymous_id)
        except AnalyticsPropertyError:
            pass
    return str(signup_id)


def _visitor_event(
    session: Session | None,
    event: str,
    *,
    signup_id: uuid.UUID,
    anonymous_id: str | None,
    **properties: Any,
) -> None:
    visitor = signup_visitor_id(signup_id=signup_id, anonymous_id=anonymous_id)
    _emit(
        session,
        lambda: client.capture(
            event,
            tenant_id=None,
            visitor_id=visitor,
            properties={"signup_id": signup_id, **properties},
        ),
    )


def signup_requested(
    *,
    signup_id: uuid.UUID,
    anonymous_id: str | None,
    starting_use_case: str | None = None,
    session: Session | None = None,
) -> None:
    """``starting_use_case`` is the template key chosen at signup, so the funnel
    can be broken down by the template a visitor started from."""
    _visitor_event(
        session,
        "signup_requested",
        signup_id=signup_id,
        anonymous_id=anonymous_id,
        starting_use_case=starting_use_case,
    )


def signup_email_verified(
    *, signup_id: uuid.UUID, anonymous_id: str | None, session: Session | None = None
) -> None:
    _visitor_event(session, "signup_email_verified", signup_id=signup_id, anonymous_id=anonymous_id)


def workspace_provisioned(
    *,
    signup_id: uuid.UUID,
    anonymous_id: str | None,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    plan: str,
    starting_use_case: str | None = None,
    session: Session | None = None,
) -> None:
    """Join the landing visitor to the new user, describe the tenant, report it."""

    visitor = signup_visitor_id(signup_id=signup_id, anonymous_id=anonymous_id)

    def send() -> None:
        client.alias(anonymous_id=visitor, user_id=user_id)
        client.group_identify(tenant_id, {"plan": plan, "self_serve": True})
        client.capture(
            "workspace_provisioned",
            tenant_id=tenant_id,
            user_id=user_id,
            properties={
                "signup_id": signup_id,
                "project_id": project_id,
                "plan": plan,
                "starting_use_case": starting_use_case,
            },
        )

    _emit(session, send)


# Activation ------------------------------------------------------------------


def first_login(*, tenant_id: uuid.UUID | None, user_id: uuid.UUID, auth_method: str) -> None:
    _milestone(
        "first_login",
        tenant_id=tenant_id,
        subject_id=user_id,
        user_id=user_id,
        auth_method=auth_method,
    )


def ai_key_connected(
    *,
    tenant_id: uuid.UUID,
    provider: str,
    user_id: uuid.UUID | None = None,
    session: Session | None = None,
) -> None:
    _capture(session, "ai_key_connected", tenant_id=tenant_id, user_id=user_id, provider=provider)


def embeddings_configured(
    *,
    tenant_id: uuid.UUID,
    provider: str,
    user_id: uuid.UUID | None = None,
    session: Session | None = None,
) -> None:
    """The organization chose the embedding model its own key pays for."""

    _capture(
        session, "embeddings_configured", tenant_id=tenant_id, user_id=user_id, provider=provider
    )


def mcp_connected(
    *, tenant_id: uuid.UUID | None, user_id: uuid.UUID, session: Session | None = None
) -> None:
    _capture(session, "mcp_connected", tenant_id=tenant_id, user_id=user_id)


def data_added(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    asset_kind: str,
    user_id: uuid.UUID | None = None,
) -> None:
    _milestone(
        "first_data_added",
        tenant_id=tenant_id,
        user_id=user_id,
        project_id=project_id,
        asset_kind=asset_kind,
    )


def entities_resolved(
    *, tenant_id: uuid.UUID | None, project_id: uuid.UUID | None, user_id: uuid.UUID | None = None
) -> None:
    _milestone(
        "first_entities_resolved", tenant_id=tenant_id, user_id=user_id, project_id=project_id
    )


def app_published(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    app_workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    session: Session | None = None,
) -> None:
    _emit(
        session,
        lambda: _milestone(
            "first_app_published",
            tenant_id=tenant_id,
            user_id=user_id,
            project_id=project_id,
            app_workspace_id=app_workspace_id,
        ),
    )


def teammate_invited(
    *,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    project_count: int,
    session: Session | None = None,
) -> None:
    _capture(
        session, "teammate_invited", tenant_id=tenant_id, user_id=user_id, item_count=project_count
    )


# Billing ---------------------------------------------------------------------


def allowance_threshold_reached(
    *, tenant_id: uuid.UUID, metric: str, threshold_pct: int, session: Session | None = None
) -> None:
    _capture(
        session,
        "allowance_threshold_reached",
        tenant_id=tenant_id,
        metric=metric,
        threshold_pct=threshold_pct,
    )


def spend_cap_reached(*, tenant_id: uuid.UUID, session: Session | None = None) -> None:
    _capture(session, "spend_cap_reached", tenant_id=tenant_id)


def invoice_finalized(
    *,
    tenant_id: uuid.UUID,
    invoice_id: uuid.UUID,
    amount_microusd: int,
    session: Session | None = None,
) -> None:
    _capture(
        session,
        "invoice_finalized",
        tenant_id=tenant_id,
        invoice_id=invoice_id,
        amount_microusd=amount_microusd,
    )


def invoice_paid(
    *,
    tenant_id: uuid.UUID,
    invoice_id: uuid.UUID,
    amount_microusd: int,
    session: Session | None = None,
) -> None:
    _capture(
        session,
        "invoice_paid",
        tenant_id=tenant_id,
        invoice_id=invoice_id,
        amount_microusd=amount_microusd,
    )


def payment_failed(
    *,
    tenant_id: uuid.UUID,
    invoice_id: uuid.UUID,
    error_code: str | None = None,
    session: Session | None = None,
) -> None:
    """``error_code`` is Stripe's code for the failed charge (``card_declined``), when known."""

    _capture(
        session,
        "payment_failed",
        tenant_id=tenant_id,
        invoice_id=invoice_id,
        error_code=_known_code(error_code),
    )


def _known_code(value: str | None) -> str | None:
    """``value`` when it is a short machine code, else None (the event still goes)."""

    if value is None:
        return None
    try:
        return clean_value("error_code", value)
    except AnalyticsPropertyError:
        return None


def billing_restricted(
    *, tenant_id: uuid.UUID, reason: str, session: Session | None = None
) -> None:
    """``reason`` is a code such as ``past_due``, ``uncollectible`` or ``spend_cap_reached``."""

    _capture(session, "billing_restricted", tenant_id=tenant_id, reason=reason)


def billing_restored(*, tenant_id: uuid.UUID, session: Session | None = None) -> None:
    _capture(session, "billing_restored", tenant_id=tenant_id)


def update_tenant_billing_group(
    *, tenant_id: uuid.UUID, billing_state: str, plan: str, session: Session | None = None
) -> None:
    """Keep the tenant group's plan and billing state current for dashboards."""

    _emit(
        session,
        lambda: client.group_identify(tenant_id, {"billing_state": billing_state, "plan": plan}),
    )


# Plan subscription -------------------------------------------------------------


def trial_started(
    *, tenant_id: uuid.UUID, plan: str, billing_interval: str, session: Session | None = None
) -> None:
    _capture(
        session,
        "trial_started",
        tenant_id=tenant_id,
        plan=plan,
        billing_interval=billing_interval,
    )


def trial_converted(
    *, tenant_id: uuid.UUID, plan: str, billing_interval: str, session: Session | None = None
) -> None:
    """The trial ended and the first plan fee was charged: the organization is paying."""

    _capture(
        session,
        "trial_converted",
        tenant_id=tenant_id,
        plan=plan,
        billing_interval=billing_interval,
    )


def plan_changed(
    *,
    tenant_id: uuid.UUID,
    plan: str,
    billing_interval: str,
    previous_plan: str,
    previous_billing_interval: str | None,
    session: Session | None = None,
) -> None:
    _capture(
        session,
        "plan_changed",
        tenant_id=tenant_id,
        plan=plan,
        billing_interval=billing_interval,
        previous_plan=previous_plan,
        previous_billing_interval=previous_billing_interval,
    )


def plan_cancellation_scheduled(
    *, tenant_id: uuid.UUID, plan: str, session: Session | None = None
) -> None:
    """The organization cancelled; the plan runs to the end of the paid period."""

    _capture(session, "plan_cancellation_scheduled", tenant_id=tenant_id, plan=plan)


def plan_cancellation_withdrawn(
    *, tenant_id: uuid.UUID, plan: str, session: Session | None = None
) -> None:
    _capture(session, "plan_cancellation_withdrawn", tenant_id=tenant_id, plan=plan)


def plan_ended(*, tenant_id: uuid.UUID, plan: str, session: Session | None = None) -> None:
    """The plan subscription ended; the organization is read-only until it subscribes again."""

    _capture(session, "plan_ended", tenant_id=tenant_id, plan=plan)


# Health ----------------------------------------------------------------------


def ai_refused(
    *,
    tenant_id: uuid.UUID | None,
    reason: str,
    user_id: uuid.UUID | None = None,
    metric: str | None = None,
) -> None:
    """``reason`` is the refusal code, for example ``ai_not_configured`` or ``tenant_budget``."""

    _capture(None, "ai_refused", tenant_id=tenant_id, user_id=user_id, reason=reason, metric=metric)


def job_failed(
    *,
    tenant_id: uuid.UUID | None,
    job_type: str,
    exception_type: str,
    attempt: int,
    will_retry: bool,
) -> None:
    _capture(
        None,
        "job_failed",
        tenant_id=tenant_id,
        job_type=job_type,
        exception_type=exception_type,
        attempt=attempt,
        will_retry=will_retry,
    )


def api_error(
    *,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    method: str,
    route: str,
    status_code: int,
    exception_type: str | None,
) -> None:
    _capture(
        None,
        "api_error",
        tenant_id=tenant_id,
        user_id=user_id,
        method=method,
        route=route,
        status_code=status_code,
        exception_type=exception_type,
    )
