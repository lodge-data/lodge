"""Pre-execution spend enforcement.

Pins the control that turns metering from measurement into refusal: the
USD budget always applies, configured token quotas apply only when the
stream they read is actually being written, and a refusal is loud rather
than swallowed by the "no model configured" handlers it travels through.
"""

from __future__ import annotations

import json
import logging
import uuid

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.ops.spend_gate import (
    SpendLimitExceededError,
    SpendRefusal,
    assert_metered_quota,
    assert_within_spend_limits,
    make_spend_gate,
)
from backend.models.access.users import User
from backend.models.tenants.quotas import TenantQuota
from backend.models.tenants.tenants import Tenant
from backend.models.usage.token_usage import TokenUsage
from backend.modules.metering import (
    METRIC_COMPUTE_MS,
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
    record_usage,
)
from backend.modules.tenants.service import create_tenant
from backend.modules.tenants.settings import TenantSettings, update_settings


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def _user(session: Session, tenant_id: uuid.UUID, email: str) -> User:
    user = User(tenant_id=tenant_id, email=email, display_name=email)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _spend_usd(
    session: Session,
    tenant_id: uuid.UUID | None,
    usd: float,
    *,
    user_id: uuid.UUID | None = None,
) -> None:
    session.add(
        TokenUsage(
            tenant_id=tenant_id,
            user_id=user_id,
            provider="openai",
            model_id="test",
            input_tokens=1,
            output_tokens=1,
            total_cost_usd=usd,
        )
    )
    session.commit()


def _set_budget(session: Session, tenant_id: uuid.UUID, usd: float | None) -> None:
    update_settings(session, tenant_id, settings=TenantSettings(max_monthly_cost_usd=usd))
    session.commit()


def _set_quota(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    metric: str = METRIC_LLM_TOKENS_INPUT,
    limit: int,
    period: str = "monthly",
    enabled: bool = True,
) -> None:
    session.add(
        TenantQuota(
            tenant_id=tenant_id,
            metric=metric,
            limit_value=limit,
            period=period,
            enabled=enabled,
        )
    )
    session.commit()


@pytest.fixture(autouse=True)
def _reset_global_caps():
    prev_user = settings.max_monthly_cost_usd_per_user
    prev_tenant = settings.max_monthly_cost_usd_per_tenant
    prev_metering = settings.metering_enabled
    settings.max_monthly_cost_usd_per_user = 0.0
    settings.max_monthly_cost_usd_per_tenant = 0.0
    yield
    settings.max_monthly_cost_usd_per_user = prev_user
    settings.max_monthly_cost_usd_per_tenant = prev_tenant
    settings.metering_enabled = prev_metering


# --- USD budget: the control that is always on -------------------------


def test_tenant_over_usd_budget_refuses(db_session: Session) -> None:
    tenant = _tenant(db_session, "gate-over")
    _set_budget(db_session, tenant.id, 10.0)
    _spend_usd(db_session, tenant.id, 12.0)

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    refusal = excinfo.value.refusal
    assert refusal.scope == "tenant_budget"
    assert refusal.used_usd == pytest.approx(12.0)
    assert refusal.limit_usd == pytest.approx(10.0)


def test_tenant_under_usd_budget_allowed(db_session: Session) -> None:
    tenant = _tenant(db_session, "gate-under")
    _set_budget(db_session, tenant.id, 10.0)
    _spend_usd(db_session, tenant.id, 3.0)

    assert_within_spend_limits(db_session, tenant_id=tenant.id)


def test_per_user_cap_refuses_independently_of_tenant(db_session: Session) -> None:
    """The per-user backstop trips even when the tenant is well under."""
    tenant = _tenant(db_session, "gate-user")
    _set_budget(db_session, tenant.id, 1000.0)
    user_id = _user(db_session, tenant.id, "gate-user@example.com").id
    _spend_usd(db_session, tenant.id, 8.0, user_id=user_id)
    settings.max_monthly_cost_usd_per_user = 5.0

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id, user_id=user_id)

    assert excinfo.value.refusal.scope == "user_budget"


def test_no_budget_configured_allows(db_session: Session) -> None:
    tenant = _tenant(db_session, "gate-uncapped")
    _spend_usd(db_session, tenant.id, 999.0)

    assert_within_spend_limits(db_session, tenant_id=tenant.id)


# --- Token quotas: only enforceable when metering writes the stream ----


def test_token_quota_refuses_when_metering_enabled(db_session: Session) -> None:
    settings.metering_enabled = True
    tenant = _tenant(db_session, "gate-quota")
    _set_quota(db_session, tenant.id, limit=1_000)
    record_usage(
        db_session,
        tenant_id=tenant.id,
        metric=METRIC_LLM_TOKENS_INPUT,
        quantity=1_500,
    )
    db_session.commit()

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    refusal = excinfo.value.refusal
    assert refusal.scope == "quota"
    assert refusal.metric == METRIC_LLM_TOKENS_INPUT
    assert refusal.limit == 1_000

    # The quota branch of client_message names which cap tripped, so an
    # operator is not left guessing between the token quota and the USD
    # budget. Distinct from the budget wording, and still carries no counts.
    message = refusal.client_message
    assert "llm tokens input" in message
    assert "monthly" in message
    assert "1000" not in message and "1500" not in message
    assert message != SpendRefusal(scope="tenant_budget", detail="x").client_message


def test_token_quota_with_metering_disabled_warns_instead_of_passing_silently(
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A quota that cannot see its usage stream is a misconfiguration.

    Enforcing it would compare against a permanent zero and allow
    everything; staying silent would let an operator believe a cap is
    live. The gate allows the call but says so.
    """
    settings.metering_enabled = False
    tenant = _tenant(db_session, "gate-quota-blind")
    _set_quota(db_session, tenant.id, limit=1)

    with caplog.at_level(logging.WARNING, logger="backend.core.ops.spend_gate"):
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    assert "metering_enabled=false" in caplog.text


def test_disabled_quota_row_is_ignored(db_session: Session) -> None:
    settings.metering_enabled = True
    tenant = _tenant(db_session, "gate-quota-off")
    _set_quota(db_session, tenant.id, limit=1, enabled=False)
    record_usage(
        db_session,
        tenant_id=tenant.id,
        metric=METRIC_LLM_TOKENS_INPUT,
        quantity=5_000,
    )
    db_session.commit()

    assert_within_spend_limits(db_session, tenant_id=tenant.id)


def test_quota_on_an_unrelated_metric_does_not_block_llm_work(
    db_session: Session,
) -> None:
    """A transform's compute overspend must not fail an agent turn."""
    settings.metering_enabled = True
    tenant = _tenant(db_session, "gate-quota-other")
    _set_quota(db_session, tenant.id, metric="compute_ms", limit=1)
    record_usage(
        db_session,
        tenant_id=tenant.id,
        metric="compute_ms",
        quantity=9_999,
    )
    db_session.commit()

    assert_within_spend_limits(db_session, tenant_id=tenant.id)


def test_included_token_allowance_aggregates_input_and_output_for_lifetime(
    db_session: Session,
) -> None:
    settings.metering_enabled = True
    tenant = _tenant(db_session, "gate-included-total")
    update_settings(
        db_session,
        tenant.id,
        settings=TenantSettings(included_llm_tokens=5_000_000),
    )
    record_usage(
        db_session,
        tenant_id=tenant.id,
        metric=METRIC_LLM_TOKENS_INPUT,
        quantity=4_000_000,
    )
    record_usage(
        db_session,
        tenant_id=tenant.id,
        metric=METRIC_LLM_TOKENS_OUTPUT,
        quantity=1_000_000,
    )
    db_session.commit()

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    assert excinfo.value.refusal.metric == "llm_tokens_total"
    assert excinfo.value.refusal.period == "total"


def test_included_token_allowance_fails_closed_without_metering(db_session: Session) -> None:
    settings.metering_enabled = False
    tenant = _tenant(db_session, "gate-included-blind")
    update_settings(
        db_session,
        tenant.id,
        settings=TenantSettings(included_llm_tokens=5_000_000),
    )
    db_session.commit()

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    assert excinfo.value.refusal.scope == "quota_configuration"


def test_compute_quota_blocks_transform_dispatch(db_session: Session) -> None:
    settings.metering_enabled = True
    tenant = _tenant(db_session, "gate-compute")
    _set_quota(db_session, tenant.id, metric=METRIC_COMPUTE_MS, limit=60_000)
    record_usage(
        db_session,
        tenant_id=tenant.id,
        metric=METRIC_COMPUTE_MS,
        quantity=60_000,
    )
    db_session.commit()

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_metered_quota(
            db_session,
            tenant_id=tenant.id,
            metric=METRIC_COMPUTE_MS,
        )

    assert excinfo.value.refusal.metric == METRIC_COMPUTE_MS


# --- Contract details other layers depend on ---------------------------


def test_refusal_is_not_a_runtime_error(db_session: Session) -> None:
    """Callers of get_active_agent catch RuntimeError to mean "unconfigured".

    A spend refusal that inherited RuntimeError would be swallowed by
    those handlers and misreported as a configuration gap.
    """
    assert not issubclass(SpendLimitExceededError, RuntimeError)


def test_event_payload_is_json_safe_and_drops_empty_fields(
    db_session: Session,
) -> None:
    tenant = _tenant(db_session, "gate-payload")
    _set_budget(db_session, tenant.id, 1.0)
    _spend_usd(db_session, tenant.id, 5.0)

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    payload = excinfo.value.refusal.as_event_payload()
    import json

    json.dumps(payload)  # must not raise: this rides the SSE wire
    assert "tenant_id" not in payload
    # A USD refusal carries no metric/period, and those keys are dropped
    # rather than rendered as nulls.
    assert "metric" not in payload
    assert payload["scope"] == "tenant_budget"


def test_event_payload_never_leaks_spend_figures(db_session: Session) -> None:
    """Spend against a cap is admin-gated data; a refusal must not echo it.

    Every route that reports tenant spend today sits behind
    ``require_system_admin``, but any member of the tenant can trigger a
    refusal. The exception text keeps the numbers for the server log; the
    client projection must not carry them in any field or in its prose.
    """
    tenant = _tenant(db_session, "gate-leak")
    _set_budget(db_session, tenant.id, 10.0)
    _spend_usd(db_session, tenant.id, 4321.99)

    with pytest.raises(SpendLimitExceededError) as excinfo:
        assert_within_spend_limits(db_session, tenant_id=tenant.id)

    refusal = excinfo.value.refusal
    # Server side keeps the figures.
    assert refusal.used_usd == pytest.approx(4321.99)
    assert "4321.99" in str(excinfo.value)

    # Client side carries none of them, in no field and in no prose.
    payload = excinfo.value.refusal.as_event_payload()
    rendered = json.dumps(payload)
    for leaked in ("4321.99", "4321", "10.00", "used_usd", "limit_usd"):
        assert leaked not in rendered, f"{leaked!r} leaked into {rendered}"
    assert payload["scope"] == "tenant_budget"
    assert "administrator" in str(payload["message"])


def test_no_tenant_scope_skips_tenant_checks(db_session: Session) -> None:
    """Background work with no request context still runs."""
    assert_within_spend_limits(db_session, tenant_id=None, user_id=None)


def test_make_spend_gate_captures_scope_at_construction(db_session: Session) -> None:
    """The loop's gate must not depend on a contextvar surviving the run."""
    tenant = _tenant(db_session, "gate-closure")
    _set_budget(db_session, tenant.id, 1.0)
    _spend_usd(db_session, tenant.id, 4.0)

    class _Factory:
        def __call__(self):
            return self

        def __enter__(self):
            return db_session

        def __exit__(self, *_exc):
            return False

    gate = make_spend_gate(_Factory(), tenant_id=tenant.id)

    with pytest.raises(SpendLimitExceededError):
        gate()
