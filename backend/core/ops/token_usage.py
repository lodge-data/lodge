"""LLM token usage recording, aggregation, and quota enforcement.

Usage recording is fire-and-forget: failures are logged but never
propagate to the caller, so a misbehaving audit table never breaks the
primary LLM request path. Quota checks, by contrast, MUST raise so the
caller can short-circuit before incurring another expensive call.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import func as sa_func
from sqlalchemy import select as sa_select
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User
from backend.models.pipelines.llm_models import LLMModel
from backend.models.usage.token_usage import TokenUsage

logger = logging.getLogger(__name__)

# Module-level session factory registration used by
# `record_usage_background`. Both the api lifespan and the dramatiq
# worker module call `configure_session_factory(factory)` at startup,
# so background LLM call sites (embeddings, entity extraction, dedup
# agent, etc.) can meter their usage without having a `session`
# threaded through every function signature.
_background_session_factory: Optional[Callable[[], Session]] = None


def configure_session_factory(factory: Callable[[], Session]) -> None:
    """Register the session factory used by record_usage_background."""
    global _background_session_factory
    _background_session_factory = factory


@dataclass(frozen=True)
class UsageSummary:
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float


@dataclass(frozen=True)
class UserUsageRow:
    user_id: Optional[uuid.UUID]
    user_email: Optional[str]
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float


def _start_of_month(now: datetime) -> datetime:
    """Return the UTC midnight at the first day of `now`'s month."""
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def _compute_cost(
    model: Optional[LLMModel],
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
) -> tuple[float, float]:
    """Return (input_cost_usd, output_cost_usd) from model pricing.

    The cache-hit subset of ``input_tokens`` is billed at the model's
    ``cached_input_price_per_1m`` (e.g. Gemini 3.5 Flash: $0.15/1M cached
    vs $1.50/1M fresh); the remainder bills at the full input rate. When
    the model has no cached rate set, cached tokens bill at the input
    rate, i.e. no discount — identical to the pre-cache behavior.

    Returns (0.0, 0.0) if the model is missing or has no pricing set —
    we still record the row with zero cost so call counts stay accurate.
    """
    if model is None:
        return 0.0, 0.0
    if model.input_price_per_1m is None:
        input_cost = 0.0
    else:
        # Clamp so a provider over-reporting cached tokens can never make
        # the fresh count negative or the cost exceed the full-rate cost.
        cached = max(0, min(cached_input_tokens, input_tokens))
        fresh = input_tokens - cached
        cached_rate = (
            model.cached_input_price_per_1m
            if model.cached_input_price_per_1m is not None
            else model.input_price_per_1m
        )
        input_cost = (fresh / 1_000_000.0) * model.input_price_per_1m + (
            cached / 1_000_000.0
        ) * cached_rate
    output_cost = (
        (output_tokens / 1_000_000.0) * model.output_price_per_1m
        if model.output_price_per_1m is not None
        else 0.0
    )
    return input_cost, output_cost


def record_usage(
    *,
    session: Session,
    user_id: Optional[uuid.UUID],
    provider: str,
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
    conversation_id: Optional[uuid.UUID] = None,
    model: Optional[LLMModel] = None,
    already_accounted: bool = False,
) -> None:
    """Record a single LLM call's usage.

    Never raises: failures are logged. The caller's primary operation
    must not be affected by audit-table unavailability.

    When ``settings.metering_enabled=True``, also emits
    ``llm_tokens_input`` and ``llm_tokens_output`` rows into the
    ``usage_events`` stream so metering dashboards / quotas
    / billing roll up token consumption alongside other metrics.
    The metering write is SAVEPOINT-isolated — emission failure
    can't roll back the primary ``TokenUsage`` row.
    """
    try:
        if already_accounted:
            return
        if model is None:
            lookup_stmt = sa_select(LLMModel).where(
                LLMModel.provider == provider,
                LLMModel.model_id == model_id,
            )
            model = session.execute(lookup_stmt).scalars().first()

        input_cost, output_cost = _compute_cost(
            model, input_tokens, output_tokens, cached_input_tokens
        )
        total_cost = input_cost + output_cost

        row = TokenUsage(
            user_id=user_id,
            provider=provider,
            model_id=model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            input_cost_usd=input_cost,
            output_cost_usd=output_cost,
            total_cost_usd=total_cost,
            conversation_id=conversation_id,
        )
        session.add(row)

        if settings.metering_enabled:
            sp = session.begin_nested()
            try:
                _emit_token_metering(
                    session,
                    user_id=user_id,
                    provider=provider,
                    model_id=model_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                )
                sp.commit()
            except Exception:
                sp.rollback()
                logger.exception(
                    "Token metering emission failed user=%s model=%s; "
                    "primary TokenUsage row still committed",
                    user_id,
                    model_id,
                )

        session.commit()
    except Exception:
        logger.exception("Failed to record token usage user=%s model=%s", user_id, model_id)
        session.rollback()


def _emit_token_metering(
    session: Session,
    *,
    user_id: Optional[uuid.UUID],
    provider: str,
    model_id: str,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Emit ``llm_tokens_input`` + ``llm_tokens_output`` rows into
    the ``usage_events`` stream. Skips zero-quantity legs
    so a prompt-only completion or a no-output call doesn't carry
    a ``quantity=0`` placeholder. Tenant + project scope come from
    the request-context middlewares; both can be ``None`` when the
    LLM call originates from a background worker (no HTTP request
    in scope), which the foundation table accepts as instance-default.

    Negative token counts are refused outright: the ``usage_events``
    foundation permits negative ``quantity`` for operator corrections via direct
    DB writes, but a negative value reaching this hook would mean a
    misbehaving upstream LLM SDK or a programmer bug. Letting it
    flow through would silently under-bill the tenant
    (``SUM(quantity)`` would go down). Refuse + log instead.
    """

    if input_tokens < 0 or output_tokens < 0:
        logger.error(
            "Refusing to meter negative token counts: input=%d output=%d provider=%s model=%s",
            input_tokens,
            output_tokens,
            provider,
            model_id,
        )
        return

    # Lazy imports keep the metering module out of the hot
    # token_usage import path when ``metering_enabled=false``.
    from backend.core.middleware.project_context import get_project_id
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.metering import (
        METRIC_LLM_TOKENS_INPUT,
        METRIC_LLM_TOKENS_OUTPUT,
    )
    from backend.modules.metering import record_usage as record_metering

    tenant_id = get_tenant_id()
    project_id = get_project_id()
    details = {"provider": provider, "model_id": model_id}

    if input_tokens > 0:
        record_metering(
            session,
            tenant_id=tenant_id,
            metric=METRIC_LLM_TOKENS_INPUT,
            quantity=input_tokens,
            user_id=user_id,
            project_id=project_id,
            details=details,
        )
    if output_tokens > 0:
        record_metering(
            session,
            tenant_id=tenant_id,
            metric=METRIC_LLM_TOKENS_OUTPUT,
            quantity=output_tokens,
            user_id=user_id,
            project_id=project_id,
            details=details,
        )


def record_usage_background(
    *,
    provider: str,
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
    user_id: Optional[uuid.UUID] = None,
    conversation_id: Optional[uuid.UUID] = None,
    already_accounted: bool = False,
) -> None:
    """Fire-and-forget usage recording for background LLM call sites.

    Opens a fresh session via the registered factory so the caller
    doesn't have to thread one through. No-op if no factory is
    registered (e.g. in standalone tests that don't need metering).
    Errors are logged and swallowed — usage accounting must never
    break a running ingestion.

    Background call sites pass `user_id=None` because there is no
    per-request user attribution (dramatiq workers run detached from
    the HTTP request that triggered them). The Usage admin page
    aggregates `user_id=None` rows under a "system" bucket so they
    still show up in the cost total.
    """
    if _background_session_factory is None:
        return
    if input_tokens <= 0 and output_tokens <= 0:
        return
    try:
        with _background_session_factory() as session:
            record_usage(
                session=session,
                user_id=user_id,
                provider=provider,
                model_id=model_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                conversation_id=conversation_id,
                already_accounted=already_accounted,
            )
    except Exception:
        logger.exception("Background record_usage failed provider=%s model=%s", provider, model_id)


def get_monthly_cost(session: Session, user_id: uuid.UUID) -> float:
    """Return the user's total LLM cost for the current calendar month."""
    cutoff = _start_of_month(datetime.now(timezone.utc))
    stmt = sa_select(sa_func.coalesce(sa_func.sum(TokenUsage.total_cost_usd), 0.0)).where(
        TokenUsage.user_id == user_id,
        TokenUsage.created_at >= cutoff,  # type: ignore[operator]
    )
    result = session.execute(stmt).scalar()
    return float(result or 0.0)


def get_monthly_cost_by_tenant(session: Session, tenant_id: uuid.UUID) -> float:
    """Return the tenant's total LLM cost for the current calendar month.

    ``token_usage`` rows are tenant-stamped on write (TenantMixin), so this
    is the sum across every user and background job attributed to the tenant.
    """
    cutoff = _start_of_month(datetime.now(timezone.utc))
    stmt = sa_select(sa_func.coalesce(sa_func.sum(TokenUsage.total_cost_usd), 0.0)).where(
        TokenUsage.tenant_id == tenant_id,
        TokenUsage.created_at >= cutoff,  # type: ignore[operator]
    )
    result = session.execute(stmt).scalar()
    return float(result or 0.0)


def tenant_budget_status(session: Session, tenant_id: uuid.UUID) -> tuple[bool, float, float]:
    """Return (over_budget, month_cost_usd, effective_cap_usd) for a tenant.

    A cap of 0 (or less) means uncapped -> never over budget. Shared by
    :mod:`backend.core.ops.spend_gate` (pre-execution refusal) and
    background enforcement (the extraction runner's budget breaker) so
    both compute the budget identically.
    """
    from backend.modules.tenants.settings import get_effective_tenant_llm_budget_usd

    cap = get_effective_tenant_llm_budget_usd(session, tenant_id)
    if cap <= 0:
        return False, 0.0, cap
    cost = get_monthly_cost_by_tenant(session, tenant_id)
    return cost >= cap, cost, cap


def tenant_over_budget(session: Session, tenant_id: uuid.UUID) -> bool:
    """True iff the tenant is at or over its effective monthly LLM budget."""
    return tenant_budget_status(session, tenant_id)[0]


def list_user_usage(
    session: Session,
    *,
    since: Optional[datetime] = None,
    limit: int = 100,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[UserUsageRow]:
    """Return per-user aggregates since `since` (default: start of month).

    ``tenant_id`` confines the aggregate to usage rows stamped with exactly that
    tenant (NULL-tenant deployment usage is excluded). ``None`` is the
    unconfined, system-admin view; callers must never derive it from a request.

    The admin "Usage" page calls this with no since to get current-month
    totals, ordered by total_cost_usd DESC.
    """
    cutoff = since or _start_of_month(datetime.now(timezone.utc))
    stmt = (
        sa_select(
            TokenUsage.user_id,
            User.email,
            sa_func.count(TokenUsage.id).label("call_count"),
            sa_func.coalesce(sa_func.sum(TokenUsage.input_tokens), 0).label("total_input_tokens"),
            sa_func.coalesce(sa_func.sum(TokenUsage.output_tokens), 0).label("total_output_tokens"),
            sa_func.coalesce(sa_func.sum(TokenUsage.total_cost_usd), 0.0).label("total_cost_usd"),
        )
        .select_from(TokenUsage)
        .join(User, TokenUsage.user_id == User.id, isouter=True)  # type: ignore[arg-type]
        .where(TokenUsage.created_at >= cutoff)  # type: ignore[operator]
        .group_by(TokenUsage.user_id, User.email)
        .order_by(sa_func.sum(TokenUsage.total_cost_usd).desc())
        .limit(limit)
    )
    if tenant_id is not None:
        stmt = stmt.where(TokenUsage.tenant_id == tenant_id)  # type: ignore[arg-type]
    rows = session.execute(stmt).all()
    return [
        UserUsageRow(
            user_id=row[0],
            user_email=row[1],
            call_count=int(row[2]),
            total_input_tokens=int(row[3]),
            total_output_tokens=int(row[4]),
            total_cost_usd=float(row[5]),
        )
        for row in rows
    ]
