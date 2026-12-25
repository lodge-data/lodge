"""Pre-execution spend enforcement for LLM work.

The metering foundation measures spend; this module refuses it. It is
the single "may this tenant spend money right now?" question, composed
from the two independent ledgers that record spend, and called before
work that costs real dollars rather than after.

Two ledgers back the two checks, and only one of them is always on:

* ``token_usage`` (USD cost) — written unconditionally by
  :func:`backend.core.ops.token_usage.record_usage` on every metered
  LLM call. The dollar budget is therefore always enforceable, which
  makes it the primary control.
* ``usage_events`` (token / compute counters) — mirrored from the same
  hook, but only when ``settings.metering_enabled`` is true, and that
  flag is off by default. A ``tenant_quotas`` row configured against a
  deployment with metering disabled would read zero usage and never
  trip.

That asymmetry is the reason :func:`assert_within_spend_limits` does not
simply call :func:`assert_quota` and trust the answer. Paid deployments
retain the USD budget as their primary control. Included-token plans and
non-LLM workloads with explicit quota rows fail closed when metering is
disabled, because their advertised limits cannot otherwise be enforced.

Why :class:`SpendLimitExceededError` is deliberately NOT a
``RuntimeError``: several callers of
:func:`backend.core.llm.dispatch.get_active_agent` catch ``RuntimeError``
to mean "no model is configured" and degrade quietly — see
``backend/modules/ontology/entity_profiles/summary.py``, which returns
``None`` and logs at debug. The pre-existing
``token_usage.QuotaExceededError`` *is* a ``RuntimeError``, so routing a
budget breach through that hierarchy would let those handlers swallow it
and report a spend refusal as a configuration gap. The distinct base
class keeps a refusal loud.

On where this is called from: credential resolution
(``dispatch.get_active_agent``) is the best available chokepoint, not a
true one. The layer actually congruent with spend is the
``record_usage`` hook, which has a dozen scattered call sites and no
shared pre-call twin; until that wrapper exists, resolution is the
narrowest place every LLM path must pass through. Its weakness is that
resolution frequency is unrelated to spend frequency — several callers
resolve once and then spend for an entire run — which is why the agent
loop gates per iteration as well.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Callable, ContextManager, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.tenants.quotas import TenantQuota
from backend.models.usage.events import UsageEvent
from backend.modules.metering import (
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
)

logger = logging.getLogger(__name__)


# The counter metrics an LLM call adds to. Compute and storage are
# enforced by their own dispatch paths; naming them here would make an
# agent turn fail for a transform's overspend.
LLM_SPEND_METRICS: tuple[str, ...] = (
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
)


#: The refusal scope when a Free organization used this month's included AI and
#: has no key of its own to take over.
FREE_AI_SCOPE = "free_ai"
#: The same refusal for an organization on a cardless Growth trial.
TRIAL_AI_SCOPE = "trial_ai"
#: The client-facing code of that refusal: the chat error card offers the
#: organization's own key (AI settings) or an upgrade (Billing & Usage).
FREE_AI_LIMIT_CODE = "free_ai_limit_reached"


@dataclass(frozen=True)
class SpendRefusal:
    """Structured description of which limit refused the work.

    ``scope`` is one of ``tenant_budget``, ``user_budget``, ``quota``,
    ``free_ai`` (a Free organization used this month's included AI) or
    ``trial_ai`` (the same on a cardless Growth trial).
    The USD scopes carry ``used_usd`` / ``limit_usd``; the quota scope
    carries ``metric`` / ``period`` / ``used`` / ``limit``.

    Those figures are for the SERVER: ``detail`` names them and is what
    gets logged. They are deliberately NOT what
    :meth:`as_event_payload` returns. A tenant's spend against its cap
    is financial data, and every existing route that reads it
    (``admin_tenant_usage_dashboard``, ``transforms_usage``) sits behind
    ``require_system_admin``. A refusal can be triggered by any
    authenticated member of the tenant, so echoing the running total
    into the 429 body or the SSE stream would route admin-gated numbers
    to whoever happened to send the next message. The client is told
    which cap stopped it and who can lift it, which is what it needs to
    act; the amounts stay server-side.

    Carries no tenant id for a related reason: the recipient is acting
    in that tenant already, so it would be one more field every
    consumer has to remember not to echo back.
    """

    scope: str
    detail: str
    used_usd: Optional[float] = None
    limit_usd: Optional[float] = None
    metric: Optional[str] = None
    period: Optional[str] = None
    used: Optional[int] = None
    limit: Optional[int] = None

    @property
    def client_message(self) -> str:
        """Operator-facing text, free of spend figures."""
        if self.scope in (FREE_AI_SCOPE, TRIAL_AI_SCOPE):
            from backend.modules.metering.write_gate import free_limit_message

            return free_limit_message("ai", trial=self.scope == TRIAL_AI_SCOPE)
        if self.scope == "user_budget":
            return "You have reached your monthly AI usage limit. Ask an administrator to raise it."
        if self.scope == "quota":
            label = (self.metric or "usage").replace("_", " ")
            return (
                f"This workspace has reached its {self.period or 'configured'} "
                f"{label} limit. Ask an administrator to raise it."
            )
        if self.scope == "quota_configuration":
            return "This workspace's usage limit is temporarily unavailable. Contact support."
        return "This workspace has reached its monthly AI budget. Ask an administrator to raise it."

    def as_event_payload(self) -> dict[str, object]:
        """JSON-safe projection for SSE events and HTTP error bodies.

        Carries the machine-readable scope (so a client can branch on
        which cap tripped) and the safe message, never the amounts —
        see the class docstring. ``metric`` / ``period`` are names, not
        usage, so they ride along to make the message actionable; keys
        whose value is ``None`` are dropped.
        """
        fields: dict[str, object | None] = {
            "scope": self.scope,
            "message": self.client_message,
            "metric": self.metric,
            "period": self.period,
        }
        return {key: value for key, value in fields.items() if value is not None}


class SpendLimitExceededError(Exception):
    """Raised before an LLM call when the payer is at or over a limit.

    Not a ``RuntimeError`` on purpose — see the module docstring.
    """

    def __init__(self, refusal: SpendRefusal) -> None:
        self.refusal = refusal
        # Read by ``backend.core.jobs.failure_codes``: the code a chat error
        # event and a failed background job carry for a refusal the
        # organization can lift itself.
        self.error_code = (
            FREE_AI_LIMIT_CODE if refusal.scope in (FREE_AI_SCOPE, TRIAL_AI_SCOPE) else None
        )
        super().__init__(refusal.detail)


def _assert_usd_budgets(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    user_id: Optional[uuid.UUID],
) -> None:
    """The always-available control: monthly USD spend.

    Mirrors :func:`backend.core.ops.token_usage.check_quota` and reuses
    its helpers rather than re-deriving the sums, so the gate and the
    dashboards can never disagree about whether a tenant is over.
    """
    from backend.core.ops.token_usage import get_monthly_cost, tenant_budget_status

    if tenant_id is not None:
        over, cost, cap = tenant_budget_status(session, tenant_id)
        if over:
            raise SpendLimitExceededError(
                SpendRefusal(
                    scope="tenant_budget",
                    detail=(
                        f"Monthly tenant LLM budget exhausted: ${cost:.2f} of ${cap:.2f} used."
                    ),
                    used_usd=cost,
                    limit_usd=cap,
                )
            )

    if user_id is None:
        return
    per_user_cap = settings.max_monthly_cost_usd_per_user
    if per_user_cap <= 0:
        return
    current = get_monthly_cost(session, user_id)
    if current >= per_user_cap:
        raise SpendLimitExceededError(
            SpendRefusal(
                scope="user_budget",
                detail=(
                    f"Monthly per-user LLM budget exhausted: "
                    f"${current:.2f} of ${per_user_cap:.2f} used."
                ),
                used_usd=current,
                limit_usd=float(per_user_cap),
            )
        )


# Tenants already warned about unenforceable quotas, so a static
# misconfiguration costs one log line rather than one per agent
# iteration forever. Process-local and deliberately unbounded-in-theory:
# it holds one UUID per misconfigured tenant, and a deployment with
# enough of those to matter has a bigger problem than this set.
_warned_unenforceable_tenants: set[uuid.UUID] = set()


def _configured_quota_scopes(
    session: Session,
    *,
    tenant_id: uuid.UUID,
) -> list[TenantQuota]:
    """Enabled LLM-spend quota rows for this tenant.

    Read first so the usage aggregation only runs for scopes an operator
    actually configured. The common case is zero rows and therefore zero
    usage queries, which keeps this callable once per agent iteration.
    Covered by ``ix_tenant_quotas_tenant_metric``.
    """
    return list(
        session.exec(
            select(TenantQuota).where(
                col(TenantQuota.tenant_id) == tenant_id,
                col(TenantQuota.metric).in_(list(LLM_SPEND_METRICS)),
                col(TenantQuota.enabled).is_(True),
            )
        ).all()
    )


def _assert_metric_quotas(session: Session, *, tenant_id: uuid.UUID) -> None:
    """Counter-metric quotas, enforced only when they can actually see usage."""
    configured = _configured_quota_scopes(session, tenant_id=tenant_id)
    if not configured:
        return

    from backend.core.enterprise_hooks import enterprise_enabled, quota_status_for_row

    if not settings.metering_enabled or not enterprise_enabled():
        if tenant_id not in _warned_unenforceable_tenants:
            _warned_unenforceable_tenants.add(tenant_id)
            reason = "metering_enabled=false" if not settings.metering_enabled else "community"
            logger.warning(
                "Tenant %s has %d enabled token quota(s) but %s; token quotas cannot be enforced. "
                "The USD budget still applies.",
                tenant_id,
                len(configured),
                reason,
            )
        return

    for quota in configured:
        # The row is already in hand; quota_status_for_row skips the
        # re-SELECT that check_quota_status would do per row.
        status = quota_status_for_row(session, quota)
        if not status.exceeded:
            continue
        raise SpendLimitExceededError(
            SpendRefusal(
                scope="quota",
                detail=(
                    f"{quota.metric} quota exhausted for this {quota.period} "
                    f"period: {status.used} of {status.limit} used."
                ),
                metric=quota.metric,
                period=quota.period,
                used=status.used,
                limit=status.limit,
            )
        )


def _assert_included_token_allowance(session: Session, *, tenant_id: uuid.UUID) -> None:
    """Enforce one lifetime input+output allowance over the existing ledger."""
    from backend.modules.tenants.settings import get_tenant_included_llm_tokens

    limit = get_tenant_included_llm_tokens(session, tenant_id)
    if limit is None:
        return
    if not settings.metering_enabled:
        raise SpendLimitExceededError(
            SpendRefusal(
                scope="quota_configuration",
                detail=(
                    f"Tenant {tenant_id} has an included-token plan but metering is disabled; "
                    "refusing generative work because the allowance cannot be enforced."
                ),
                metric="llm_tokens_total",
                period="total",
            )
        )
    used = int(
        session.exec(
            select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
                col(UsageEvent.tenant_id) == tenant_id,
                col(UsageEvent.metric).in_(list(LLM_SPEND_METRICS)),
            )
        ).one()
        or 0
    )
    if used < limit:
        return
    raise SpendLimitExceededError(
        SpendRefusal(
            scope="quota",
            detail=f"Lifetime included LLM token allowance exhausted: {used} of {limit} used.",
            metric="llm_tokens_total",
            period="total",
            used=used,
            limit=limit,
        )
    )


def assert_metered_quota(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    metric: str,
) -> None:
    """Enforce configured quota rows for a non-LLM metered workload."""
    if tenant_id is None:
        return
    rows = list(
        session.exec(
            select(TenantQuota).where(
                col(TenantQuota.tenant_id) == tenant_id,
                col(TenantQuota.metric) == metric,
                col(TenantQuota.enabled).is_(True),
            )
        ).all()
    )
    if not rows:
        return
    from backend.core.enterprise_hooks import enterprise_enabled, quota_status_for_row

    if not settings.metering_enabled or not enterprise_enabled():
        raise SpendLimitExceededError(
            SpendRefusal(
                scope="quota_configuration",
                detail=(
                    f"Tenant {tenant_id} has an enabled {metric} quota but metering is disabled; "
                    "refusing work because the quota cannot be enforced."
                ),
                metric=metric,
            )
        )

    for row in rows:
        status = quota_status_for_row(session, row)
        if not status.exceeded:
            continue
        raise SpendLimitExceededError(
            SpendRefusal(
                scope="quota",
                detail=(
                    f"{metric} quota exhausted for this {row.period} period: "
                    f"{status.used} of {status.limit} used."
                ),
                metric=metric,
                period=row.period,
                used=status.used,
                limit=status.limit,
            )
        )


def assert_within_spend_limits(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
) -> None:
    """Raise :class:`SpendLimitExceededError` if the payer is over a limit.

    ``tenant_id`` defaults to the ambient request tenant. It resolves to
    ``None`` in background workers that carry no request context; the
    tenant-scoped checks are skipped in that case and the per-user cap
    still applies, matching how ``record_usage`` attributes the same work
    to the instance-default bucket.

    ``user_id`` has NO ambient fallback, and that is a real limit rather
    than an oversight to read past: there is no actor contextvar to read
    (``tenant_context`` and ``project_context`` exist; a user one does
    not). So the per-user cap, ``max_monthly_cost_usd_per_user``, is
    enforced only where a caller passes the actor explicitly. The
    tenant budget is the control that holds everywhere. Giving the
    per-user cap the same reach means adding actor plumbing to the auth
    middleware, which is a larger change than this one.

    Call this BEFORE spending, at both the entry to an LLM path and
    inside any loop that can spend repeatedly. A single entry check
    cannot stop a run that crosses its cap on iteration 40.
    """
    from backend.core.middleware.tenant_context import get_tenant_id

    scope = tenant_id if tenant_id is not None else get_tenant_id()
    try:
        _assert_payer_within_limits(session, scope=scope, user_id=user_id)
    except SpendLimitExceededError as exc:
        from backend.modules.analytics import events as analytics_events

        analytics_events.ai_refused(
            tenant_id=scope,
            user_id=user_id,
            reason=exc.refusal.scope,
            metric=exc.refusal.metric,
        )
        raise


def _assert_payer_within_limits(
    session: Session, *, scope: Optional[uuid.UUID], user_id: Optional[uuid.UUID]
) -> None:
    from backend.modules.metering.ai_funding import funding_policy

    if funding_policy(session, scope) is not None:
        # Funding is selected by each transport request, including repeated
        # calls on a cached client. Historical mixed-payer token totals cannot
        # decide whether Lodge owes the next call. Explicit per-user spending
        # controls still apply independently of which account pays.
        _assert_usd_budgets(session, tenant_id=None, user_id=user_id)
        return

    _assert_usd_budgets(session, tenant_id=scope, user_id=user_id)
    if scope is not None:
        _assert_included_token_allowance(session, tenant_id=scope)
        _assert_metric_quotas(session, tenant_id=scope)


def make_spend_gate(
    session_factory: Callable[[], ContextManager[Session]],
    *,
    tenant_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
) -> Callable[[], None]:
    """Build the zero-argument gate the agent loop calls each iteration.

    The loop holds no session, so it takes a callable and the caller
    closes over its own factory. The scope is captured *now*, at
    construction time on the request/job that owns the run, because the
    ambient tenant contextvar is not guaranteed to still be set by the
    time an iteration deep in a long run calls back.

    A gate that cannot reach the database must not silently stop
    refusing, so connection failures propagate rather than being
    swallowed into an allow.
    """

    def _gate() -> None:
        with session_factory() as session:
            assert_within_spend_limits(
                session,
                tenant_id=tenant_id,
                user_id=user_id,
            )

    return _gate


__all__ = [
    "FREE_AI_LIMIT_CODE",
    "FREE_AI_SCOPE",
    "TRIAL_AI_SCOPE",
    "LLM_SPEND_METRICS",
    "SpendLimitExceededError",
    "SpendRefusal",
    "assert_metered_quota",
    "assert_within_spend_limits",
    "make_spend_gate",
]
