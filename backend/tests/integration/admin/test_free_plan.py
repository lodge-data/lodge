"""The Free plan: allowances, a monthly AI credit with no card, and the saved key taking over.

``start_free_plan`` puts Free in force on a new organization and grants
Lodge-paid AI on one included model. Admission funds it without a card or a
subscription. Once the month's credit is used, a key saved in AI settings pays
on the organization's own chosen model, and without one AI stops with
``free_ai_limit_reached``. The credit counts from the first of each month.
Starting Free also records a new organization's database usage, so worker
jobs can run before the first scheduled sample.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.llm.config import AgentConfig
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.settings.tenant_store import set_tenant_override
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import UsageEvent
from backend.modules.billing import free_plan
from backend.modules.billing.free_plan import (
    FreePlanError,
    grant_free_ai_credit,
    start_free_plan,
)
from backend.modules.metering import (
    METRIC_DATABASE_BYTES,
    ai_funding,
    customer_ai_setup,
    latest_usage,
    record_usage,
)
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_credits import CreditGrantError, build_credit_policy
from backend.modules.metering.ai_funding import (
    FREE_AI_LIMIT_REACHED,
    admit_ai_call,
    settle_ai_call,
)
from backend.modules.metering.customer_ai import clear_customer_only_cache
from backend.modules.metering.policy import AIFundingPolicy, ResourcePolicy
from backend.modules.metering.presets import FREE_AI_MONTHLY_USD, FREE_PRESET
from backend.modules.tenants.settings import parse_settings, update_settings

pytestmark = pytest.mark.integration

AZURE_KEY = "azure-platform-key"
AZURE_BASE = "https://lodge-free-test.openai.azure.com/openai/v1"
CHAT = ("azure_openai", "free-terra-test")
EMBEDDING = ("openai", "free-embedding-test")
OWN_CHAT = ("openai", "free-own-chat-test")
OWN_KEY = "sk-tenant-own-key"


@pytest.fixture
def shared_sessions(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: nullcontext(db_session))
    monkeypatch.setattr(
        db_session_module, "_control_session_factory", lambda: nullcontext(db_session)
    )
    return db_session


@pytest.fixture(autouse=True)
def _platform(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "provider_azure_openai_api_key", AZURE_KEY)
    monkeypatch.setattr(settings, "provider_azure_openai_api_base", AZURE_BASE)
    monkeypatch.setattr(settings, "provider_openai_api_key", "openai-platform-key")
    monkeypatch.setattr(settings, "openai_embedding_model", f"{EMBEDDING[0]}:{EMBEDDING[1]}")
    monkeypatch.setattr(free_plan, "FREE_AI_PROVIDER", CHAT[0])
    monkeypatch.setattr(free_plan, "FREE_AI_MODEL", CHAT[1])
    clear_customer_only_cache()
    yield
    clear_customer_only_cache()


def _model(session: Session, provider: str, model_id: str, **fields: object) -> LLMModel:
    row = session.exec(
        select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model_id)
    ).first()
    if row is None:
        row = LLMModel(provider=provider, model_id=model_id, display_name=model_id)
    row.enabled = True
    row.input_price_per_1m = 1.0
    row.output_price_per_1m = 5.0
    for name, value in fields.items():
        setattr(row, name, value)
    session.add(row)
    session.flush()
    return row


@pytest.fixture
def catalog(shared_sessions: Session) -> None:
    _model(shared_sessions, *CHAT, supports_tools=True, supports_vision=True)
    _model(shared_sessions, *OWN_CHAT, supports_tools=True, supports_vision=False)
    _model(
        shared_sessions,
        *EMBEDDING,
        supports_embedding=True,
        embedding_dimensions=1536,
        output_price_per_1m=0.0,
    )


def _new_org(session: Session, **fields: object) -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    tenant = Tenant(name=f"Free {suffix}", slug=f"free-{suffix}", **fields)
    session.add(tenant)
    session.flush()
    return tenant


def _funding(tenant: Tenant) -> AIFundingPolicy:
    return AIFundingPolicy.model_validate(tenant.settings_json["ai_funding"])


def _chat_agent(**fields: object) -> AgentConfig:
    return AgentConfig(api_key="", base_url=None, model=CHAT[1], provider=CHAT[0], **fields)


def _use_up_credit(session: Session, tenant: Tenant) -> None:
    call = admit_ai_call(session, tenant_id=tenant.id, project_id=None, agent=_chat_agent())
    assert call is not None and call.payer == "lodge"
    settle_ai_call(session, call, {"prompt_tokens": 2_000_000, "completion_tokens": 2_000_000})


def _save_own_key(session: Session, tenant: Tenant) -> None:
    set_tenant_override(session, tenant.id, "provider_openai_api_key", OWN_KEY, commit=False)
    set_tenant_override(
        session, tenant.id, "agent_model", f"{OWN_CHAT[0]}:{OWN_CHAT[1]}", commit=False
    )
    session.flush()


@pytest.mark.usefixtures("catalog")
def test_start_free_plan_puts_free_in_force_with_its_ai_credit(shared_sessions: Session) -> None:
    tenant = _new_org(shared_sessions)

    start_free_plan(shared_sessions, tenant)

    assert tenant.plan == "free"
    assert tenant.billing_state == "active"
    assert tenant.stripe_subscription_id is None
    resources = ResourcePolicy.model_validate(tenant.settings_json["resources"])
    assert resources == FREE_PRESET.resources
    assert resources.free is True
    assert tenant.settings_json["max_projects"] == FREE_PRESET.max_projects
    assert tenant.settings_json["max_users"] == FREE_PRESET.max_users
    funding = _funding(tenant)
    assert funding.mode == "funded"
    assert funding.included_monthly_usd == FREE_AI_MONTHLY_USD
    assert funding.after_allowance == "customer_key"
    assert funding.agent_model is not None
    assert (funding.agent_model.provider, funding.agent_model.model) == CHAT
    assert [(m.provider, m.model) for m in funding.included_models or []] == [CHAT, EMBEDDING]


@pytest.mark.usefixtures("catalog")
def test_start_free_plan_twice_changes_nothing(shared_sessions: Session) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    shared_sessions.refresh(tenant)
    first = parse_settings(tenant.settings_json)

    start_free_plan(shared_sessions, tenant)

    shared_sessions.refresh(tenant)
    assert parse_settings(tenant.settings_json) == first
    assert tenant.plan == "free"
    assert tenant.billing_state == "active"


@pytest.mark.usefixtures("catalog")
def test_start_free_plan_keeps_lodge_paid_ai_an_operator_already_granted(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(shared_sessions)
    grant = build_credit_policy(
        shared_sessions, tenant.id, provider=CHAT[0], model=CHAT[1], monthly_usd=25.0, current=None
    )
    update_settings(
        shared_sessions,
        tenant.id,
        settings=parse_settings(tenant.settings_json).model_copy(update={"ai_funding": grant}),
    )
    shared_sessions.refresh(tenant)

    start_free_plan(shared_sessions, tenant)

    funding = _funding(tenant)
    assert funding.included_monthly_usd == 25.0
    assert funding.after_allowance == "pause"


@pytest.mark.parametrize(
    "fields",
    [
        {"plan": "starter", "billing_state": "active"},
        {"plan": "growth", "billing_state": "past_due"},
        {"marketplace": "microsoft"},
    ],
)
def test_start_free_plan_refuses_an_organization_that_pays(
    shared_sessions: Session, fields: dict
) -> None:
    tenant = _new_org(shared_sessions, **fields)
    before = (tenant.plan, dict(tenant.settings_json or {}))

    with pytest.raises(FreePlanError, match="pays for a plan"):
        start_free_plan(shared_sessions, tenant)

    assert (tenant.plan, dict(tenant.settings_json or {})) == before


@pytest.mark.usefixtures("catalog")
def test_an_ended_paid_plan_may_move_to_free(shared_sessions: Session) -> None:
    tenant = _new_org(shared_sessions, plan="starter", billing_state="canceled")

    start_free_plan(shared_sessions, tenant)

    assert tenant.plan == "free"
    assert tenant.billing_state == "active"


@pytest.mark.usefixtures("catalog")
def test_a_refused_credit_leaves_free_in_force_and_can_be_granted_later(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = _new_org(shared_sessions)
    monkeypatch.setattr(settings, "provider_azure_openai_api_key", "")

    with pytest.raises(CreditGrantError, match="no API key"):
        start_free_plan(shared_sessions, tenant)

    shared_sessions.refresh(tenant)
    assert tenant.plan == "free"
    assert tenant.billing_state == "active"
    assert _funding(tenant).mode == "customer_only"

    monkeypatch.setattr(settings, "provider_azure_openai_api_key", AZURE_KEY)
    grant_free_ai_credit(shared_sessions, tenant)

    shared_sessions.refresh(tenant)
    assert _funding(tenant).mode == "funded"
    assert _funding(tenant).after_allowance == "customer_key"


@pytest.mark.usefixtures("catalog")
def test_free_ai_runs_on_lodge_keys_without_a_card(shared_sessions: Session) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    assert tenant.card_fingerprint is None

    call = admit_ai_call(
        shared_sessions,
        tenant_id=tenant.id,
        project_id=None,
        agent=_chat_agent(),
        requires_tools=True,
    )

    assert call is not None
    assert call.payer == "lodge"
    assert (call.agent.provider, call.agent.model) == CHAT
    assert call.agent.api_key == AZURE_KEY


@pytest.mark.usefixtures("catalog")
def test_free_ai_stops_when_the_organization_is_not_in_good_standing(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    tenant.billing_state = "restricted"
    shared_sessions.flush()

    with pytest.raises(AdmissionRefused, match="inactive_subscription"):
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=_chat_agent())


@pytest.mark.usefixtures("catalog")
def test_used_up_credit_without_a_saved_key_is_free_ai_limit_reached(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    _use_up_credit(shared_sessions, tenant)

    with pytest.raises(AdmissionRefused) as chat:
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=_chat_agent())
    with pytest.raises(AdmissionRefused) as embedding:
        admit_ai_call(
            shared_sessions,
            tenant_id=tenant.id,
            project_id=None,
            agent=AgentConfig(api_key="", base_url=None, model=EMBEDDING[1], provider=EMBEDDING[0]),
            purpose="embedding",
        )

    assert chat.value.reason == FREE_AI_LIMIT_REACHED
    assert embedding.value.reason == FREE_AI_LIMIT_REACHED


@pytest.mark.usefixtures("catalog")
def test_the_credit_refills_on_the_first_of_the_month(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    _use_up_credit(shared_sessions, tenant)
    with pytest.raises(AdmissionRefused, match=FREE_AI_LIMIT_REACHED):
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=_chat_agent())

    now = datetime.now(timezone.utc)
    next_month = (
        datetime(now.year + 1, 1, 1, tzinfo=timezone.utc)
        if now.month == 12
        else datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc)
    )
    monkeypatch.setattr(ai_funding, "month_start", lambda: next_month)

    call = admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=_chat_agent())
    assert call is not None and call.payer == "lodge"


@pytest.mark.usefixtures("catalog")
def test_a_saved_key_takes_over_on_the_organizations_own_model(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    _save_own_key(shared_sessions, tenant)
    _use_up_credit(shared_sessions, tenant)

    call = admit_ai_call(
        shared_sessions,
        tenant_id=tenant.id,
        project_id=None,
        agent=_chat_agent(supports_vision=True),
        requires_tools=True,
    )

    assert call is not None
    assert call.payer == "customer"
    assert (call.agent.provider, call.agent.model) == OWN_CHAT
    assert call.agent.api_key == OWN_KEY


@pytest.mark.usefixtures("catalog")
def test_a_saved_key_also_pays_for_embeddings_once_the_credit_is_used(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(shared_sessions)
    start_free_plan(shared_sessions, tenant)
    _save_own_key(shared_sessions, tenant)
    _use_up_credit(shared_sessions, tenant)

    call = admit_ai_call(
        shared_sessions,
        tenant_id=tenant.id,
        project_id=None,
        agent=AgentConfig(api_key="", base_url=None, model=EMBEDDING[1], provider=EMBEDDING[0]),
        purpose="embedding",
    )

    assert call is not None
    assert call.payer == "customer"
    assert (call.agent.provider, call.agent.model) == EMBEDDING
    assert call.agent.api_key == OWN_KEY


def _save_agent_key_over_a_pausing_credit(session: Session, tenant: Tenant) -> AIFundingPolicy:
    grant = build_credit_policy(
        session, tenant.id, provider=CHAT[0], model=CHAT[1], monthly_usd=0.01, current=None
    )
    update_settings(
        session,
        tenant.id,
        settings=parse_settings(tenant.settings_json).model_copy(update={"ai_funding": grant}),
    )
    customer_ai_setup._commit_choice(
        session,
        tenant.id,
        customer_ai_setup.SetupChoice(
            provider=OWN_CHAT[0], model=OWN_CHAT[1], api_key=OWN_KEY, api_base=None
        ),
        "agent_model",
        updated_by="admin",
    )
    session.refresh(tenant)
    return _funding(tenant)


@pytest.mark.usefixtures("catalog")
def test_saving_an_agent_key_leaves_an_operators_credit_on_a_contract_plan_alone(
    shared_sessions: Session,
) -> None:
    """An operator's credit for a managed or contract organization pauses as
    the operator set it; only Free and the Growth trial hand over to a key."""
    funding = _save_agent_key_over_a_pausing_credit(
        shared_sessions, _new_org(shared_sessions, plan="enterprise")
    )
    assert funding.after_allowance == "pause"
    assert funding.customer_provider is None


@pytest.mark.usefixtures("catalog")
def test_saving_an_agent_key_lets_it_take_over_from_a_pausing_credit(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(shared_sessions, plan="free")
    grant = build_credit_policy(
        shared_sessions, tenant.id, provider=CHAT[0], model=CHAT[1], monthly_usd=0.01, current=None
    )
    update_settings(
        shared_sessions,
        tenant.id,
        settings=parse_settings(tenant.settings_json).model_copy(update={"ai_funding": grant}),
    )
    shared_sessions.refresh(tenant)
    assert _funding(tenant).after_allowance == "pause"

    customer_ai_setup._commit_choice(
        shared_sessions,
        tenant.id,
        customer_ai_setup.SetupChoice(
            provider=OWN_CHAT[0], model=OWN_CHAT[1], api_key=OWN_KEY, api_base=None
        ),
        "agent_model",
        updated_by="admin",
    )

    shared_sessions.refresh(tenant)
    funding = _funding(tenant)
    assert funding.after_allowance == "customer_key"
    assert (funding.customer_provider, funding.customer_model) == OWN_CHAT
    assert funding.included_monthly_usd == 0.01

    _use_up_credit(shared_sessions, tenant)
    call = admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=_chat_agent())
    assert call is not None and call.payer == "customer"
    assert (call.agent.provider, call.agent.model) == OWN_CHAT


@pytest.mark.usefixtures("catalog")
def test_saving_an_agent_key_leaves_customer_only_funding_alone(
    shared_sessions: Session,
) -> None:
    tenant = _new_org(
        shared_sessions,
        settings_json={
            "ai_funding": {
                "mode": "customer_only",
                "included_monthly_usd": 0,
                "included_models": [],
            }
        },
    )

    customer_ai_setup._commit_choice(
        shared_sessions,
        tenant.id,
        customer_ai_setup.SetupChoice(
            provider=OWN_CHAT[0], model=OWN_CHAT[1], api_key=OWN_KEY, api_base=None
        ),
        "agent_model",
        updated_by="admin",
    )

    shared_sessions.refresh(tenant)
    funding = _funding(tenant)
    assert funding.mode == "customer_only"
    assert funding.customer_provider is None


@pytest.mark.usefixtures("catalog")
def test_a_new_free_organization_has_a_database_measurement_and_keeps_a_real_one(
    shared_sessions: Session,
) -> None:
    new = _new_org(shared_sessions)
    measured = _new_org(shared_sessions)
    with tenant_scope(measured.id):
        record_usage(
            shared_sessions, tenant_id=measured.id, metric=METRIC_DATABASE_BYTES, quantity=4096
        )

    start_free_plan(shared_sessions, new)
    start_free_plan(shared_sessions, measured)
    start_free_plan(shared_sessions, new)

    with tenant_scope(new.id):
        new_events = shared_sessions.exec(
            select(UsageEvent).where(
                UsageEvent.tenant_id == new.id, UsageEvent.metric == METRIC_DATABASE_BYTES
            )
        ).all()
    with tenant_scope(measured.id):
        kept = latest_usage(shared_sessions, tenant_id=measured.id, metric=METRIC_DATABASE_BYTES)
    assert [event.quantity for event in new_events] == [0]
    assert kept == 4096
