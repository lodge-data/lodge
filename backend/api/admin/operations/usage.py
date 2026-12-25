"""Admin endpoints for LLM cost metering."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import and_
from sqlalchemy import func as sa_func
from sqlalchemy import select as sa_select

import backend.core.ops.token_usage as usage_ops
from backend.api.auth import is_system_admin_request
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.models.pipelines.llm_models import LLMModel
from backend.models.usage.token_usage import TokenUsage

router = APIRouter(prefix="/admin/usage", tags=["admin", "usage"])


class ActiveModelUsageResponse(BaseModel):
    role: str
    model_id: str
    provider: Optional[str]
    display_name: Optional[str]
    input_price_per_1m: Optional[float]
    output_price_per_1m: Optional[float]
    supports_embedding: bool
    available_in_registry: bool


class UsageTotalsResponse(BaseModel):
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    total_input_cost_usd: float
    total_output_cost_usd: float
    total_cost_usd: float
    chat_call_count: int
    chat_tokens: int
    chat_cost_usd: float
    embedding_call_count: int
    embedding_tokens: int
    embedding_cost_usd: float


class UserUsageResponse(BaseModel):
    user_id: Optional[uuid.UUID]
    user_email: Optional[str]
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    percent_of_monthly_cap: Optional[float]


class ModelUsageResponse(BaseModel):
    provider: str
    model_id: str
    display_name: Optional[str]
    supports_embedding: bool
    call_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    total_input_cost_usd: float
    total_output_cost_usd: float
    total_cost_usd: float
    input_price_per_1m: Optional[float]
    output_price_per_1m: Optional[float]


class RecentUsageResponse(BaseModel):
    created_at: str
    user_email: Optional[str]
    provider: str
    model_id: str
    input_tokens: int
    output_tokens: int
    total_cost_usd: float
    conversation_id: Optional[uuid.UUID]


class UsageSummaryResponse(BaseModel):
    month_start_iso: str
    max_monthly_cost_usd_per_user: float
    token_limits_enabled: bool
    totals: UsageTotalsResponse
    active_models: list[ActiveModelUsageResponse]
    models: list[ModelUsageResponse]
    recent: list[RecentUsageResponse]
    users: list[UserUsageResponse]


def _month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def _active_model_row(
    *,
    role: str,
    model_id: str,
    rows_by_model_id: dict[str, LLMModel | None],
) -> ActiveModelUsageResponse:
    row = rows_by_model_id.get(model_id)
    return ActiveModelUsageResponse(
        role=role,
        model_id=row.model_id if row else model_id,
        provider=row.provider if row else None,
        display_name=row.display_name if row else None,
        input_price_per_1m=row.input_price_per_1m if row else None,
        output_price_per_1m=row.output_price_per_1m if row else None,
        supports_embedding=bool(row.supports_embedding) if row else role == "embedding",
        available_in_registry=row is not None,
    )


@router.get("", response_model=UsageSummaryResponse)
def get_usage_summary(
    limit: int = Query(default=100, ge=1, le=500),
    admin: AuthUser = Depends(require_tenant_capability("tenant.model_compute.manage")),
) -> UsageSummaryResponse:
    """Per-user LLM cost aggregates for the current calendar month.

    A system admin sees the whole deployment. Any other caller sees only usage
    stamped with their own tenant, matched exactly: NULL-tenant (deployment)
    usage and other tenants' users are never returned. ``active_models`` and
    ``max_monthly_cost_usd_per_user`` are deployment-wide settings and are
    returned unchanged to every caller.

    Rows are ordered by total cost descending so the highest spenders
    appear first. Includes the quota cap for the frontend to highlight
    users approaching their limit.
    """
    month_start = _month_start()
    tenant_scope: Optional[uuid.UUID] = None
    if not is_system_admin_request(admin):
        tenant_scope = admin.tenant_id if admin.tenant_id is not None else get_tenant_id()
        if tenant_scope is None:
            # No tenant resolves: nothing is attributable to this caller.
            return _empty_summary(month_start)
    with get_session() as session:
        rows = usage_ops.list_user_usage(session, limit=limit, tenant_id=tenant_scope)
        model_rows = session.execute(sa_select(LLMModel)).scalars().all()
        model_by_id: dict[str, LLMModel | None] = {}
        for row in model_rows:
            model_by_id[row.model_id] = None if row.model_id in model_by_id else row
        model_by_id.update({f"{row.provider}:{row.model_id}": row for row in model_rows})
        select_any = cast(Any, sa_select)

        model_usage_stmt = (
            select_any(
                TokenUsage.provider,
                TokenUsage.model_id,
                LLMModel.display_name,
                LLMModel.supports_embedding,
                LLMModel.input_price_per_1m,
                LLMModel.output_price_per_1m,
                sa_func.count(cast(Any, TokenUsage.id)).label("call_count"),
                sa_func.coalesce(sa_func.sum(TokenUsage.input_tokens), 0).label("input_tokens"),
                sa_func.coalesce(sa_func.sum(TokenUsage.output_tokens), 0).label("output_tokens"),
                sa_func.coalesce(sa_func.sum(TokenUsage.input_cost_usd), 0.0).label("input_cost"),
                sa_func.coalesce(sa_func.sum(TokenUsage.output_cost_usd), 0.0).label("output_cost"),
                sa_func.coalesce(sa_func.sum(TokenUsage.total_cost_usd), 0.0).label("total_cost"),
            )
            .select_from(TokenUsage)
            .join(
                LLMModel,
                and_(
                    cast(Any, LLMModel.provider) == TokenUsage.provider,
                    cast(Any, LLMModel.model_id) == TokenUsage.model_id,
                ),
                isouter=True,
            )
            .where(TokenUsage.created_at >= month_start)  # type: ignore[operator]
            .group_by(
                TokenUsage.provider,
                TokenUsage.model_id,
                LLMModel.display_name,
                LLMModel.supports_embedding,
                LLMModel.input_price_per_1m,
                LLMModel.output_price_per_1m,
            )
            .order_by(sa_func.sum(TokenUsage.total_cost_usd).desc())
            .limit(limit)
        )
        recent_stmt = (
            select_any(TokenUsage, User.email)
            .join(User, TokenUsage.user_id == User.id, isouter=True)  # type: ignore[arg-type]
            .where(TokenUsage.created_at >= month_start)  # type: ignore[operator]
            .order_by(TokenUsage.created_at.desc())  # type: ignore[attr-defined]
            .limit(25)
        )
        if tenant_scope is not None:
            model_usage_stmt = model_usage_stmt.where(TokenUsage.tenant_id == tenant_scope)
            recent_stmt = recent_stmt.where(TokenUsage.tenant_id == tenant_scope)
        model_usage_rows = session.execute(model_usage_stmt).all()
        recent_rows = session.execute(recent_stmt).all()

    model_usage = [
        ModelUsageResponse(
            provider=str(row[0]),
            model_id=str(row[1]),
            display_name=row[2],
            supports_embedding=bool(row[3]),
            call_count=int(row[6]),
            total_input_tokens=int(row[7]),
            total_output_tokens=int(row[8]),
            total_tokens=int(row[7]) + int(row[8]),
            total_input_cost_usd=float(row[9]),
            total_output_cost_usd=float(row[10]),
            total_cost_usd=float(row[11]),
            input_price_per_1m=row[4],
            output_price_per_1m=row[5],
        )
        for row in model_usage_rows
    ]
    totals = _usage_totals(model_usage)
    cap = settings.max_monthly_cost_usd_per_user
    return UsageSummaryResponse(
        month_start_iso=month_start.isoformat(),
        max_monthly_cost_usd_per_user=cap,
        token_limits_enabled=cap > 0,
        totals=totals,
        active_models=[
            _active_model_row(
                role="agent",
                model_id=(settings.agent_model or "").strip(),
                rows_by_model_id=model_by_id,
            ),
            _active_model_row(
                role="embedding",
                model_id=(settings.openai_embedding_model or "").strip(),
                rows_by_model_id=model_by_id,
            ),
        ],
        models=model_usage,
        recent=[
            RecentUsageResponse(
                created_at=row[0].created_at.isoformat(),
                user_email=row[1],
                provider=row[0].provider,
                model_id=row[0].model_id,
                input_tokens=row[0].input_tokens,
                output_tokens=row[0].output_tokens,
                total_cost_usd=row[0].total_cost_usd,
                conversation_id=row[0].conversation_id,
            )
            for row in recent_rows
        ],
        users=[
            UserUsageResponse(
                user_id=r.user_id,
                user_email=r.user_email,
                call_count=r.call_count,
                total_input_tokens=r.total_input_tokens,
                total_output_tokens=r.total_output_tokens,
                total_cost_usd=r.total_cost_usd,
                percent_of_monthly_cap=(r.total_cost_usd / cap * 100.0) if cap > 0 else None,
            )
            for r in rows
        ],
    )


def _empty_summary(month_start: datetime) -> UsageSummaryResponse:
    """Summary for a caller with no resolvable tenant: no usage rows to attribute."""
    cap = settings.max_monthly_cost_usd_per_user
    return UsageSummaryResponse(
        month_start_iso=month_start.isoformat(),
        max_monthly_cost_usd_per_user=cap,
        token_limits_enabled=cap > 0,
        totals=_usage_totals([]),
        active_models=[],
        models=[],
        recent=[],
        users=[],
    )


def _usage_totals(rows: list[ModelUsageResponse]) -> UsageTotalsResponse:
    call_count = sum(row.call_count for row in rows)
    input_tokens = sum(row.total_input_tokens for row in rows)
    output_tokens = sum(row.total_output_tokens for row in rows)
    input_cost = sum(row.total_input_cost_usd for row in rows)
    output_cost = sum(row.total_output_cost_usd for row in rows)
    embedding_rows = [row for row in rows if row.supports_embedding]
    chat_rows = [row for row in rows if not row.supports_embedding]
    return UsageTotalsResponse(
        call_count=call_count,
        total_input_tokens=input_tokens,
        total_output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        total_input_cost_usd=input_cost,
        total_output_cost_usd=output_cost,
        total_cost_usd=input_cost + output_cost,
        chat_call_count=sum(row.call_count for row in chat_rows),
        chat_tokens=sum(row.total_tokens for row in chat_rows),
        chat_cost_usd=sum(row.total_cost_usd for row in chat_rows),
        embedding_call_count=sum(row.call_count for row in embedding_rows),
        embedding_tokens=sum(row.total_tokens for row in embedding_rows),
        embedding_cost_usd=sum(row.total_cost_usd for row in embedding_rows),
    )
