"""Pure rules of the cardless Growth trial and the plan Checkout: no database, no Stripe."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from backend.models.tenants.tenants import Tenant
from backend.modules.billing.growth_trial import trial_email_key
from backend.modules.billing.plan_checkout import _app_origin, _checked_return_path
from backend.modules.billing.stripe_api import BillingError, BillingNotConfigured
from backend.modules.billing.summary import trial_countdown
from backend.modules.metering.policy import ResourcePolicy
from backend.modules.metering.presets import (
    GROWTH_PRESET,
    GROWTH_TRIAL_DAYS,
    GROWTH_TRIAL_PRESET,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def _tenant(**fields: object) -> Tenant:
    values: dict[str, object] = {"name": "Acme", "slug": "acme", "plan": "growth"}
    values.update(fields)
    return Tenant(**values)


def test_a_cardless_trial_is_growth_trialing_with_no_subscription_or_marketplace() -> None:
    assert _tenant(billing_state="trialing").on_growth_trial is True
    assert _tenant(billing_state="active").on_growth_trial is False
    assert _tenant(billing_state="trialing", plan="starter").on_growth_trial is False
    subscribed = _tenant(billing_state="trialing", stripe_subscription_id="sub_1")
    assert subscribed.on_growth_trial is False
    assert _tenant(billing_state="trialing", marketplace="microsoft").on_growth_trial is False


def test_the_trial_preset_is_growth_with_every_allowance_hard() -> None:
    assert GROWTH_TRIAL_DAYS == 14
    assert GROWTH_TRIAL_PRESET.key == "growth"
    assert GROWTH_TRIAL_PRESET.max_users == GROWTH_PRESET.max_users
    assert GROWTH_TRIAL_PRESET.max_projects == GROWTH_PRESET.max_projects
    trial = GROWTH_TRIAL_PRESET.resources
    paid = GROWTH_PRESET.resources
    assert [(a.metric, a.limit, a.period) for a in trial.allowances] == [
        (a.metric, a.limit, a.period) for a in paid.allowances
    ]
    assert trial.max_concurrent_jobs == paid.max_concurrent_jobs
    assert not any(allowance.billed for allowance in trial.allowances)
    assert all(allowance.billed for allowance in paid.allowances)
    assert (trial.free, trial.growth_trial) == (True, True)
    assert trial.exhausted_reason == "trial_limit_reached"


def test_a_trial_policy_must_also_be_hard() -> None:
    with pytest.raises(ValidationError, match="Growth trial"):
        ResourcePolicy(growth_trial=True, free=False)
    assert ResourcePolicy(free=True).exhausted_reason == "free_limit_reached"
    assert ResourcePolicy().exhausted_reason == "allowance_exhausted"


@pytest.mark.parametrize(
    ("left", "days"),
    [
        (timedelta(days=14), 14),
        (timedelta(days=13, hours=1), 14),
        (timedelta(hours=3), 1),
        (timedelta(seconds=0), 0),
        (timedelta(hours=-5), 0),
    ],
)
def test_days_left_round_up_and_stop_at_zero(left: timedelta, days: int) -> None:
    tenant = _tenant(billing_state="trialing", trial_ends_at=NOW + left)

    assert trial_countdown(tenant, now=NOW) == (NOW + left, days)


def test_no_countdown_outside_a_trial() -> None:
    assert trial_countdown(_tenant(billing_state="active"), now=NOW) == (None, None)
    assert trial_countdown(
        _tenant(billing_state="active", trial_ends_at=NOW + timedelta(days=2)), now=NOW
    ) == (None, None)
    assert trial_countdown(_tenant(billing_state="trialing"), now=NOW) == (None, None)


def test_no_countdown_for_a_trial_stripe_runs_on_a_subscription() -> None:
    subscribed = _tenant(
        billing_state="trialing",
        trial_ends_at=NOW + timedelta(days=2),
        stripe_subscription_id="sub_123",
    )
    assert trial_countdown(subscribed, now=NOW) == (None, None)


@pytest.mark.parametrize(
    "path",
    ["/projects/1/chat/2", "/admin/billing-usage?upgrade=done", "/"],
)
def test_checkout_returns_to_paths_inside_lodge(path: str) -> None:
    assert _checked_return_path(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example.com/",
        "//evil.example.com/",
        "/\\evil.example.com",
        "projects/1",
        "javascript:alert(1)",
        "/projects/1\n",
    ],
)
def test_checkout_never_returns_outside_lodge(path: str) -> None:
    with pytest.raises(BillingError, match="inside Lodge"):
        _checked_return_path(path)


def test_the_app_origin_needs_a_web_address() -> None:
    assert _app_origin("https://lodge.example.com/") == "https://lodge.example.com"
    for broken in ("", "lodge.example.com", "ftp://lodge.example.com"):
        with pytest.raises(BillingNotConfigured):
            _app_origin(broken or " ")


@pytest.mark.parametrize(
    ("email", "inbox"),
    [
        ("Dana@Plant.Example", "dana@plant.example"),
        ("dana+trial2@plant.example", "dana@plant.example"),
        ("d.a.n.a+x@gmail.com", "dana@gmail.com"),
        ("dana@googlemail.com", "dana@gmail.com"),
        # Dots matter outside Gmail: they can be different people.
        ("d.ana@plant.example", "d.ana@plant.example"),
    ],
)
def test_one_inbox_has_one_trial_key(email: str, inbox: str) -> None:
    assert trial_email_key(email) == inbox
