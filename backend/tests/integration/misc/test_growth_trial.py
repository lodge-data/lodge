"""The cardless 14-day Growth trial: starting it, its hard limits, upgrading and running out.

``start_growth_trial`` moves a Free organization onto Growth's features and
allowances, all hard, with the included-AI credit and no card. One trial per
organization and per administrator email, recorded durably. Upgrading through
Checkout ends the trial when the subscription links; the daily sweep moves a
trial that ran out to Free, keeping everything the organization made.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.llm.config import AgentConfig
from backend.models.access.users import User
from backend.models.pipelines.llm_models import LLMModel
from backend.models.projects.projects import Project
from backend.models.tenants.growth_trials import GrowthTrial
from backend.models.tenants.tenants import Tenant
from backend.modules.billing import free_plan
from backend.modules.billing.free_plan import start_free_plan
from backend.modules.billing.growth_trial import (
    EMAIL_HAD_TRIAL,
    NO_VERIFIED_ADMIN,
    NOT_ON_FREE,
    ORGANIZATION_HAD_TRIAL,
    GrowthTrialRefused,
    expire_growth_trials,
    start_growth_trial,
)
from backend.modules.billing.plan_features import plan_includes
from backend.modules.billing.plan_limits import job_slot_wait_message, limit_refusal
from backend.modules.billing.webhook import process_event
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_funding import (
    TRIAL_AI_LIMIT_REACHED,
    admit_ai_call,
    settle_ai_call,
)
from backend.modules.metering.customer_ai import clear_customer_only_cache
from backend.modules.metering.policy import AIFundingPolicy
from backend.modules.metering.presets import (
    FREE_AI_MONTHLY_USD,
    FREE_PRESET,
    GROWTH_TRIAL_DAYS,
    GROWTH_TRIAL_PRESET,
)
from backend.modules.tenants.limits import TenantLimitExceededError
from backend.tests.support.billing_plans import resources_of, route_client, stripe_event
from backend.tests.support.fake_stripe import PRICES
from backend.tests.support.fake_stripe_checkout import install_fake_stripe_checkout

pytestmark = pytest.mark.integration

AZURE_KEY = "azure-platform-key"
CHAT = ("azure_openai", "trial-terra-test")
EMBEDDING = ("openai", "trial-embedding-test")
FRONTEND = "https://lodge.example.com"


@pytest.fixture
def shared_sessions(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: nullcontext(db_session))
    monkeypatch.setattr(
        db_session_module, "_control_session_factory", lambda: nullcontext(db_session)
    )
    return db_session


@pytest.fixture(autouse=True)
def _platform(monkeypatch: pytest.MonkeyPatch, shared_sessions: Session) -> Iterator[None]:
    monkeypatch.setattr(settings, "provider_azure_openai_api_key", AZURE_KEY)
    monkeypatch.setattr(
        settings, "provider_azure_openai_api_base", "https://trial.openai.azure.com/openai/v1"
    )
    monkeypatch.setattr(settings, "provider_openai_api_key", "openai-platform-key")
    monkeypatch.setattr(settings, "openai_embedding_model", f"{EMBEDDING[0]}:{EMBEDDING[1]}")
    monkeypatch.setattr(free_plan, "FREE_AI_PROVIDER", CHAT[0])
    monkeypatch.setattr(free_plan, "FREE_AI_MODEL", CHAT[1])
    for provider, model_id, extra in (
        (*CHAT, {"supports_tools": True, "supports_vision": True}),
        (*EMBEDDING, {"supports_embedding": True, "embedding_dimensions": 1536}),
    ):
        row = shared_sessions.exec(
            select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model_id)
        ).first() or LLMModel(provider=provider, model_id=model_id, display_name=model_id)
        row.enabled = True
        row.input_price_per_1m = 1.0
        row.output_price_per_1m = 0.0 if extra.get("supports_embedding") else 5.0
        for name, value in extra.items():
            setattr(row, name, value)
        shared_sessions.add(row)
    shared_sessions.flush()
    clear_customer_only_cache()
    yield
    clear_customer_only_cache()


@pytest.fixture
def fake_stripe(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "frontend_url", FRONTEND)
    return install_fake_stripe_checkout(monkeypatch)


def _free_org(session: Session, *, email: str | None = None, verified: bool = True) -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    tenant = Tenant(name=f"Trial {suffix}", slug=f"trial-{suffix}")
    session.add(tenant)
    session.flush()
    session.add(
        User(
            email=email or f"Founder-{suffix}@Example.com",
            display_name="Founder",
            is_admin=True,
            is_active=True,
            email_verified_at=datetime.now(timezone.utc) if verified else None,
            tenant_id=tenant.id,
        )
    )
    session.flush()
    start_free_plan(session, tenant)
    session.flush()
    return tenant


def _trial_row(session: Session, tenant: Tenant) -> GrowthTrial:
    return session.exec(select(GrowthTrial).where(GrowthTrial.tenant_id == tenant.id)).one()


def _funding(tenant: Tenant) -> AIFundingPolicy:
    return AIFundingPolicy.model_validate(tenant.settings_json["ai_funding"])


def _projects(session: Session, tenant: Tenant, count: int) -> None:
    owner = session.exec(select(User).where(User.tenant_id == tenant.id)).first()
    assert owner is not None
    for index in range(count):
        session.add(Project(name=f"Project {index}", tenant_id=tenant.id, owner_id=owner.id))
    session.flush()


def test_a_trial_puts_growth_in_force_with_hard_limits_and_the_ai_credit(
    shared_sessions: Session,
) -> None:
    tenant = _free_org(shared_sessions, email="Founder.Case@Example.COM")
    started = datetime.now(timezone.utc)

    trial = start_growth_trial(shared_sessions, tenant, now=started)

    assert (tenant.plan, tenant.billing_state) == ("growth", "trialing")
    assert tenant.on_growth_trial is True
    assert tenant.trial_ends_at == started + timedelta(days=GROWTH_TRIAL_DAYS)
    assert tenant.stripe_subscription_id is None and tenant.spend_cap_usd is None
    resources = resources_of(tenant)
    assert resources == GROWTH_TRIAL_PRESET.resources
    assert resources.free and resources.growth_trial
    assert not any(allowance.billed for allowance in resources.allowances)
    assert resources.exhausted_reason == "trial_limit_reached"
    assert tenant.settings_json["max_users"] == 25
    assert tenant.settings_json["max_projects"] is None
    assert plan_includes(tenant, "sso") is True
    funding = _funding(tenant)
    assert (funding.mode, funding.after_allowance) == ("funded", "customer_key")
    assert funding.included_monthly_usd == FREE_AI_MONTHLY_USD
    assert trial.email == "founder.case@example.com"
    assert (trial.started_at, trial.ends_at) == (started, tenant.trial_ends_at)
    assert trial.ended_at is None and trial.outcome is None


def test_starting_the_same_trial_again_changes_nothing(shared_sessions: Session) -> None:
    tenant = _free_org(shared_sessions)
    first = start_growth_trial(shared_sessions, tenant)
    ends_at = tenant.trial_ends_at

    again = start_growth_trial(shared_sessions, tenant, now=ends_at)

    assert again.id == first.id
    assert tenant.trial_ends_at == ends_at
    assert (
        len(
            shared_sessions.exec(
                select(GrowthTrial).where(GrowthTrial.tenant_id == tenant.id)
            ).all()
        )
        == 1
    )


def test_an_organization_gets_one_trial(shared_sessions: Session) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, tenant, now=datetime.now(timezone.utc) - timedelta(days=15))
    expire_growth_trials(shared_sessions)
    shared_sessions.refresh(tenant)
    assert tenant.plan == "free"

    with pytest.raises(GrowthTrialRefused) as refused:
        start_growth_trial(shared_sessions, tenant)

    assert refused.value.code == ORGANIZATION_HAD_TRIAL
    assert tenant.plan == "free"


def test_an_email_gets_one_trial_even_after_its_organization_is_gone(
    shared_sessions: Session,
) -> None:
    email = f"repeat-{uuid.uuid4().hex[:6]}@example.com"
    first = _free_org(shared_sessions, email=email)
    row = start_growth_trial(shared_sessions, first)
    # What deleting the organization leaves: the record, with no tenant.
    row.tenant_id = None
    shared_sessions.add(row)
    shared_sessions.flush()
    second = _free_org(shared_sessions, email=email.upper())

    with pytest.raises(GrowthTrialRefused) as refused:
        start_growth_trial(shared_sessions, second)

    assert refused.value.code == EMAIL_HAD_TRIAL
    assert (second.plan, second.billing_state) == ("free", "active")


def test_address_variants_of_one_inbox_share_its_trial(shared_sessions: Session) -> None:
    name = f"repeat{uuid.uuid4().hex[:6]}"
    first = _free_org(shared_sessions, email=f"{name}@gmail.com")
    start_growth_trial(shared_sessions, first)

    for variant in (
        f"{name}+2@gmail.com",
        f"{name[:3]}.{name[3:]}@gmail.com",
        f"{name}@googlemail.com",
    ):
        again = _free_org(shared_sessions, email=variant)
        with pytest.raises(GrowthTrialRefused) as refused:
            start_growth_trial(shared_sessions, again)
        assert refused.value.code == EMAIL_HAD_TRIAL
        assert again.plan == "free"


def test_a_trial_needs_free_and_a_verified_administrator(shared_sessions: Session) -> None:
    unverified = _free_org(shared_sessions, verified=False)
    with pytest.raises(GrowthTrialRefused) as refused:
        start_growth_trial(shared_sessions, unverified)
    assert refused.value.code == NO_VERIFIED_ADMIN

    paying = _free_org(shared_sessions)
    paying.plan = "starter"
    shared_sessions.add(paying)
    shared_sessions.flush()
    with pytest.raises(GrowthTrialRefused) as refused:
        start_growth_trial(shared_sessions, paying)
    assert refused.value.code == NOT_ON_FREE
    assert (
        shared_sessions.exec(
            select(GrowthTrial).where(GrowthTrial.tenant_id.in_([unverified.id, paying.id]))
        ).all()
        == []
    )


def test_the_growth_trial_record_survives_an_organization_purge() -> None:
    from backend.core.db.tenant_policies import EXEMPT_TABLES
    from backend.modules.tenants.lifecycle import RETAINED_ON_PURGE

    assert "growth_trials" in RETAINED_ON_PURGE
    assert "growth_trials" in EXEMPT_TABLES


def test_trial_ai_runs_without_a_card_and_stops_with_trial_wording(
    shared_sessions: Session,
) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, tenant)
    agent = AgentConfig(api_key="", base_url=None, model=CHAT[1], provider=CHAT[0])

    call = admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=agent)
    assert call is not None and call.payer == "lodge"
    settle_ai_call(
        shared_sessions, call, {"prompt_tokens": 2_000_000, "completion_tokens": 2_000_000}
    )

    with pytest.raises(AdmissionRefused) as refused:
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=agent)
    assert refused.value.reason == TRIAL_AI_LIMIT_REACHED


def test_trial_limits_answer_free_limit_reached_in_trial_words(shared_sessions: Session) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, tenant)
    exc = TenantLimitExceededError(
        resource="user", quota_key="max_users", limit=25, current=25, requested=1
    )

    refusal = limit_refusal(shared_sessions, tenant.id, exc)

    assert refusal.status_code == 402
    assert refusal.detail["code"] == "free_limit_reached"
    assert refusal.detail["resource"] == "users"
    assert refusal.detail["message"].startswith("Your Growth trial")
    assert refusal.detail["billing_url"] == "/admin/billing-usage"
    assert "Growth trial" in job_slot_wait_message(shared_sessions, tenant.id)


def test_a_trial_that_ran_out_moves_to_free_and_keeps_its_data(shared_sessions: Session) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(
        shared_sessions, tenant, now=datetime.now(timezone.utc) - timedelta(days=14, hours=1)
    )
    _projects(shared_sessions, tenant, 4)
    running = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, running)

    sweep = expire_growth_trials(shared_sessions)

    shared_sessions.refresh(tenant)
    assert sweep.moved_to_free >= 1 and sweep.failed == 0
    assert (tenant.plan, tenant.billing_state, tenant.trial_ends_at) == ("free", "active", None)
    assert resources_of(tenant) == FREE_PRESET.resources
    assert tenant.settings_json["max_projects"] == FREE_PRESET.max_projects
    assert _funding(tenant).after_allowance == "customer_key"
    projects = shared_sessions.exec(select(Project).where(Project.tenant_id == tenant.id)).all()
    assert len(projects) >= 4
    trial = _trial_row(shared_sessions, tenant)
    assert trial.outcome == "moved_to_free" and trial.ended_at is not None
    shared_sessions.refresh(running)
    assert running.on_growth_trial is True
    assert _trial_row(shared_sessions, running).ended_at is None
    over_limit = TenantLimitExceededError(
        resource="project", quota_key="max_projects", limit=2, current=len(projects)
    )
    refusal = limit_refusal(shared_sessions, tenant.id, over_limit)
    assert refusal.status_code == 402
    assert refusal.detail["code"] == "free_limit_reached"
    assert refusal.detail["message"].startswith("Your free workspace")


def test_the_sweep_closes_trials_that_upgraded_or_lost_their_organization(
    shared_sessions: Session,
) -> None:
    past = datetime.now(timezone.utc) - timedelta(days=20)
    upgraded = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, upgraded, now=past)
    upgraded.stripe_subscription_id = f"sub_{uuid.uuid4().hex[:8]}"
    upgraded.billing_state = "active"
    shared_sessions.add(upgraded)
    gone = _free_org(shared_sessions)
    orphan = start_growth_trial(shared_sessions, gone, now=past)
    orphan.tenant_id = None
    shared_sessions.add(orphan)
    shared_sessions.flush()

    expire_growth_trials(shared_sessions)

    assert _trial_row(shared_sessions, upgraded).outcome == "upgraded"
    shared_sessions.refresh(upgraded)
    assert upgraded.plan == "growth"
    shared_sessions.refresh(orphan)
    assert orphan.outcome == "organization_deleted"


def test_one_failing_trial_does_not_hold_the_others(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.billing import growth_trial

    past = datetime.now(timezone.utc) - timedelta(days=20)
    broken = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, broken, now=past)
    healthy = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, healthy, now=past + timedelta(minutes=1))
    real_move = growth_trial.move_trial_to_free

    def move(session: Session, tenant: Tenant) -> None:
        if tenant.id == broken.id:
            raise RuntimeError("database hiccup")
        real_move(session, tenant)

    monkeypatch.setattr(growth_trial, "move_trial_to_free", move)
    monkeypatch.setattr(shared_sessions, "commit", shared_sessions.flush)
    monkeypatch.setattr(shared_sessions, "rollback", lambda: None)

    sweep = expire_growth_trials(shared_sessions)

    assert sweep.failed == 1
    assert _trial_row(shared_sessions, healthy).outcome == "moved_to_free"
    assert _trial_row(shared_sessions, broken).ended_at is None


@pytest.mark.parametrize(("plan", "interval"), [("growth", "year"), ("starter", "month")])
def test_upgrading_during_the_trial_starts_the_plan_and_ends_the_trial(
    shared_sessions: Session, fake_stripe, plan: str, interval: str
) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, tenant)
    client = route_client(shared_sessions, tenant)

    response = client.post("/api/billing/self/upgrade", json={"plan": plan, "interval": interval})

    assert response.status_code == 200, response.text
    [checkout_id] = fake_stripe.checkout_sessions_by_id
    created = fake_stripe.checkout_sessions_by_id[checkout_id]
    assert created["line_items"] == [{"price": PRICES[(plan, interval)], "quantity": 1}]
    assert "trial_period_days" not in (created.get("subscription_data") or {})
    completed = fake_stripe.complete_checkout(checkout_id, fingerprint="fp_trial_upgrade")
    outcome = process_event(shared_sessions, stripe_event("checkout.session.completed", completed))

    shared_sessions.refresh(tenant)
    assert outcome == "subscription_linked"
    assert (tenant.plan, tenant.billing_interval, tenant.billing_state) == (
        plan,
        interval,
        "active",
    )
    assert tenant.on_growth_trial is False and tenant.trial_ends_at is None
    assert tenant.spend_cap_usd == Decimal("100")
    resources = resources_of(tenant)
    assert resources.free is False and resources.growth_trial is False
    assert all(allowance.billed for allowance in resources.allowances)
    trial = _trial_row(shared_sessions, tenant)
    assert trial.outcome == "upgraded" and trial.ended_at is not None
    summary = client.get("/api/billing/self").json()
    assert (summary["plan"], summary["trial_ends_at"], summary["days_left"]) == (plan, None, None)


def test_billing_reports_the_trial_end_and_days_left(shared_sessions: Session, fake_stripe) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, tenant, now=datetime.now(timezone.utc) - timedelta(days=4))
    client = route_client(shared_sessions, tenant)

    summary = client.get("/api/billing/self").json()
    status_body = client.get("/api/billing/self/status").json()

    for body in (summary, status_body):
        assert (body["plan"], body["billing_state"]) == ("growth", "trialing")
        assert body["days_left"] == GROWTH_TRIAL_DAYS - 4
        assert datetime.fromisoformat(body["trial_ends_at"]) == tenant.trial_ends_at
        assert body["upgrade_offered"] is True
    # Nothing is charged at the trial's end: the organization picks a plan or moves to Free.
    assert summary["fee_usd"] is None and summary["next_charge_usd"] is None
    # A trial can pay for a plan in Checkout, so Billing offers the plans.
    assert summary["plan_changes_enabled"] is True

    tenant.trial_ends_at = datetime.now(timezone.utc) - timedelta(hours=2)
    shared_sessions.add(tenant)
    shared_sessions.flush()
    assert client.get("/api/billing/self/status").json()["days_left"] == 0


def test_the_daily_expiry_task_is_registered() -> None:
    from backend.core.ops.scheduled_tasks.registry_metering import metering_tasks
    from backend.modules.billing.growth_trial import run_growth_trial_expiry

    tasks = {task.name: task for task in metering_tasks()}

    task = tasks["growth_trial_expiry_daily"]
    assert task.handler is run_growth_trial_expiry
    assert task.cron == "25 0 * * *"


def test_the_trial_ends_when_the_subscription_event_arrives_before_checkout(
    shared_sessions: Session, fake_stripe
) -> None:
    tenant = _free_org(shared_sessions)
    start_growth_trial(shared_sessions, tenant)
    client = route_client(shared_sessions, tenant)
    client.post("/api/billing/self/upgrade", json={"plan": "growth", "interval": "month"})
    [checkout_id] = fake_stripe.checkout_sessions_by_id
    completed = fake_stripe.complete_checkout(checkout_id, fingerprint="fp_event_order")
    subscription = fake_stripe.subscriptions_by_id[completed["subscription"]]

    first = process_event(
        shared_sessions, stripe_event("customer.subscription.updated", dict(subscription))
    )
    second = process_event(shared_sessions, stripe_event("checkout.session.completed", completed))

    shared_sessions.refresh(tenant)
    assert first == "subscription_active"
    assert second == "already_linked"
    assert (tenant.plan, tenant.billing_state, tenant.trial_ends_at) == ("growth", "active", None)
    assert tenant.spend_cap_usd == Decimal("100")
    assert _trial_row(shared_sessions, tenant).outcome == "upgraded"
