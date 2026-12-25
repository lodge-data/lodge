"""Pure billing rules: compute units, worker slots, the read-only gate's paths, the plans."""

from __future__ import annotations

import sys
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config import settings
from backend.core.middleware.resource_metering import billing_gated
from backend.modules.metering.compute_units import (
    inference_compute_ms,
    replica_vcpu_equivalents,
    worker_compute_ms,
)
from backend.modules.metering.policy import AIFundingPolicy, ResourcePolicy
from backend.modules.metering.presets import (
    FREE_PRESET,
    GROWTH_PRESET,
    PAID_PLAN_PRESETS,
    PLAN_PRESETS,
    STARTER_PRESET,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
HOUR_MS = 3_600_000


@dataclass
class Profile:
    cpu_millicores: int
    memory_mib: int
    accelerator_name: str | None = None
    accelerator_count: int = 0
    concurrent_requests: int = 1
    gpu_rate_microusd_per_second: int = 0


M3_RESOLVER = Profile(
    cpu_millicores=8000,
    memory_mib=56 * 1024,
    accelerator_name="NVIDIA T4",
    accelerator_count=1,
    concurrent_requests=8,
)


def test_worker_compute_scales_wall_time_by_the_slot_vcpus(monkeypatch):
    monkeypatch.setattr(settings, "worker_vcpus", 4.0)
    assert worker_compute_ms(HOUR_MS) == 4 * HOUR_MS

    monkeypatch.setattr(settings, "worker_vcpus", 0.5)
    assert worker_compute_ms(HOUR_MS) == HOUR_MS // 2
    assert worker_compute_ms(-5) == 0


def test_t4_replica_costs_its_vcpus_extra_memory_and_gpu():
    # 8 vCPU + (56 - 16) GiB x 0.1 + one T4 at 2.433.
    assert replica_vcpu_equivalents(M3_RESOLVER) == pytest.approx(14.433)


def test_inference_is_charged_its_share_of_the_replica():
    # One second on a replica shared by eight requests: 14.433 / 8 vCPU-seconds.
    assert inference_compute_ms(M3_RESOLVER, 1000) == 1805


def test_cpu_replica_without_extra_memory_is_its_vcpus():
    encoder = Profile(cpu_millicores=4000, memory_mib=8 * 1024, concurrent_requests=4)
    assert replica_vcpu_equivalents(encoder) == pytest.approx(4.0)
    assert inference_compute_ms(encoder, 2000) == 2000


def test_unmeasured_accelerator_converts_its_configured_rate(monkeypatch):
    # 200 micro-USD a second is 720,000 an hour, 7.2 units at 100,000 each.
    monkeypatch.setattr(settings, "compute_unit_rate_microusd", 100_000)
    gpu = Profile(
        cpu_millicores=1000,
        memory_mib=2048,
        accelerator_name="NVIDIA A100",
        accelerator_count=1,
        gpu_rate_microusd_per_second=200,
    )
    assert replica_vcpu_equivalents(gpu) == pytest.approx(8.2)


@pytest.mark.skipif(
    not (REPO_ROOT / "scripts/deploy/containerapp_worker_topology.py").exists(),
    reason="hosted worker topology is not in the public tree",
)
def test_every_worker_lane_meters_its_vcpus_per_execution_slot():
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "deploy"))
    import containerapp_worker_topology as topology

    for lane, config in topology.LANE_CONFIG.items():
        env = config["env"]
        slot_vcpus = float(env["LODGE_WORKER_VCPUS"])
        threads = int(env["LODGE_WORKER_THREADS"])
        assert slot_vcpus * threads == config["resources"]["cpu"], lane


@pytest.mark.parametrize(
    ("method", "path", "gated"),
    [
        ("GET", "/api/projects", False),
        ("HEAD", "/api/projects", False),
        ("POST", "/api/projects", True),
        ("PATCH", "/api/entities/1", True),
        ("DELETE", "/api/documents/1", True),
        ("POST", "/api/auth/login", False),
        ("PUT", "/api/billing/self/spend-cap", False),
        ("POST", "/api/billing/stripe/webhook", False),
        ("POST", "/api/realtime/sessions", False),
        ("PUT", "/api/admin/tenant-config/llm-budget", False),
        ("PUT", "/api/admin/ai-setup/agent", False),
        ("PUT", "/api/admin/tenants/0f8fad5b-d9cb-469f-a165-70867728950e/ai-funding", False),
        ("PUT", "/api/admin/tenants/0f8fad5b-d9cb-469f-a165-70867728950e/settings", False),
        ("POST", "/api/projects/1/export", False),
        ("POST", "/api/projects/1/exporter", True),
        ("POST", "/api/billingx", True),
    ],
)
def test_read_only_tenants_keep_reads_billing_settings_and_exports(method, path, gated):
    assert billing_gated(method, path) is gated


GIB = 1024**3


def _allowances(settings_json: dict) -> dict:
    resources = ResourcePolicy.model_validate(settings_json["resources"])
    return {a.metric: a for a in resources.allowances}


@pytest.mark.parametrize(
    ("preset", "fees", "included", "caps"),
    [
        (STARTER_PRESET, (29, 290), (20, 2, 10, 10), (5, 3, 2)),
        (GROWTH_PRESET, (149, 1_490), (100, 10, 50, 50), (25, None, 5)),
    ],
)
def test_plans_carry_their_fee_soft_allowances_and_limits(preset, fees, included, caps):
    settings_json = preset.tenant_settings()

    funding = AIFundingPolicy.model_validate(settings_json["ai_funding"])
    assert funding.mode == "customer_only" and funding.included_monthly_usd == 0
    allowances = _allowances(settings_json)
    assert set(allowances) == {"compute_ms", "database_bytes", "storage_bytes", "egress_bytes"}
    assert all(a.billed for a in allowances.values())
    compute_h, database_gb, files_gb, egress_gb = included
    assert allowances["compute_ms"].limit == compute_h * HOUR_MS
    assert allowances["database_bytes"].limit == database_gb * GIB
    assert allowances["storage_bytes"].limit == files_gb * GIB
    assert allowances["egress_bytes"].limit == egress_gb * GIB
    assert (preset.monthly_price_usd, preset.yearly_price_usd) == fees
    users, projects, jobs = caps
    assert (settings_json["max_users"], settings_json["max_projects"]) == (users, projects)
    assert ResourcePolicy.model_validate(settings_json["resources"]).max_concurrent_jobs == jobs
    assert "plan_tier" not in settings_json


def test_free_plan_has_hard_monthly_allowances_and_small_caps():
    settings_json = FREE_PRESET.tenant_settings()
    resources = ResourcePolicy.model_validate(settings_json["resources"])
    allowances = _allowances(settings_json)

    assert resources.free and resources.exhausted_reason == "free_limit_reached"
    assert not any(a.billed for a in allowances.values())
    assert allowances["compute_ms"].limit == 5 * HOUR_MS
    assert allowances["compute_ms"].period == "monthly"
    assert allowances["database_bytes"].limit == GIB // 2
    assert allowances["database_bytes"].period == "total"
    assert allowances["storage_bytes"].limit == 2 * GIB
    assert allowances["storage_bytes"].period == "total"
    assert allowances["egress_bytes"].limit == 2 * GIB
    assert allowances["egress_bytes"].period == "monthly"
    assert resources.max_concurrent_jobs == 1
    assert (settings_json["max_users"], settings_json["max_projects"]) == (3, 2)
    assert (FREE_PRESET.monthly_price_usd, FREE_PRESET.yearly_price_usd) == (0, 0)
    assert AIFundingPolicy.model_validate(settings_json["ai_funding"]).mode == "customer_only"
    assert PLAN_PRESETS["free"] is FREE_PRESET and "free" not in PAID_PLAN_PRESETS
    assert ResourcePolicy().exhausted_reason == "allowance_exhausted"


def test_a_stored_trial_flag_no_longer_validates():
    with pytest.raises(ValidationError):
        ResourcePolicy.model_validate({"allowances": [], "trial": True})


def test_subscription_statuses_map_to_billing_states():
    from types import SimpleNamespace

    from backend.modules.billing import plans

    def state(status, current="active", failed=False):
        tenant = SimpleNamespace(id=None, billing_state=current)
        original = plans.has_failed_usage_invoice
        plans.has_failed_usage_invoice = lambda *_: failed
        try:
            return plans._state_for(None, tenant, status)
        finally:
            plans.has_failed_usage_invoice = original

    assert state("trialing") == "trialing"
    assert state("active", current="trialing") == "active"
    assert state("active", failed=True) == "past_due"
    assert state("active", current="restricted", failed=True) == "restricted"
    assert state("past_due") == "past_due"
    assert state("incomplete") == "past_due"
    assert state("past_due", current="restricted") == "restricted"
    assert state("unpaid") == "restricted"
    assert state("paused") == "restricted"
    assert state("canceled") == "canceled"
    assert state("incomplete_expired") == "canceled"


def test_fees_and_prices_resolve_both_ways(monkeypatch):
    from backend.modules.billing import plans
    from backend.modules.billing.stripe_api import BillingNotConfigured

    monkeypatch.setattr(settings, "stripe_price_starter_month", "price_sm")
    monkeypatch.setattr(settings, "stripe_price_starter_year", "price_sy")
    monkeypatch.setattr(settings, "stripe_price_growth_month", "price_gm")
    monkeypatch.setattr(settings, "stripe_price_growth_year", "")

    assert plans.plan_for_price("price_gm") == ("growth", "month")
    assert plans.plan_for_price("price_unknown") is None
    assert plans.plan_for_price(None) is None
    assert plans.price_for("starter", "year") == "price_sy"
    with pytest.raises(BillingNotConfigured, match="GROWTH_YEAR"):
        plans.price_for("growth", "year")
    assert not plans.plan_changes_enabled()
    assert plans.fee_usd("growth", "year") == 1_490
    assert plans.fee_usd("starter", "month") == 29
    assert plans.fee_usd("enterprise", None) is None


def test_read_only_refusals_share_the_402_contract():
    from backend.modules.metering.write_gate import (
        BILLING_BLOCKS,
        BILLING_MESSAGES,
        BILLING_REFUSALS,
        billing_refusal,
    )

    assert BILLING_BLOCKS == {"billing_restricted", "spend_cap_reached", "subscription_canceled"}
    assert BILLING_REFUSALS == BILLING_BLOCKS
    for reason in BILLING_REFUSALS:
        refusal = billing_refusal(reason)
        assert refusal.status_code == 402
        assert refusal.detail["billing_url"] == "/admin/billing-usage"
        assert "workspace" not in BILLING_MESSAGES[reason]
        assert "trial" not in BILLING_MESSAGES[reason].lower()


@pytest.mark.parametrize("resource", ["ai", "compute", "storage", "egress", "projects", "users"])
def test_free_limit_refusals_name_the_resource_and_the_way_out(resource):
    from backend.modules.metering.write_gate import free_limit_refusal

    refusal = free_limit_refusal(resource)

    assert refusal.status_code == 402
    detail = refusal.detail
    assert detail["code"] == "free_limit_reached"
    assert detail["resource"] == resource
    assert detail["billing_url"] == "/admin/billing-usage"
    assert detail["message"].startswith("Your free workspace")
    assert "upgrade" in detail["message"].lower()
    assert "\u2014" not in detail["message"] and ";" not in detail["message"]
    if resource == "ai":
        assert detail["ai_settings_url"] == "/admin/ai"
        assert "own AI key" in detail["message"]
    else:
        assert "ai_settings_url" not in detail


@pytest.mark.parametrize(
    ("metric", "resource"),
    [
        ("compute_ms", "compute"),
        ("cpu_ms", "compute"),
        ("storage_bytes", "storage"),
        ("database_bytes", "storage"),
        ("egress_bytes", "egress"),
        ("ai_cost_microusd", "ai"),
    ],
)
def test_metered_allowances_map_to_free_resources(metric, resource):
    from backend.modules.metering.write_gate import free_resource

    assert free_resource(metric) == resource


def test_request_admission_answers_a_free_limit_with_the_free_402():
    from backend.core.middleware.resource_metering import _refusal
    from backend.modules.metering.admission import AdmissionRefused

    refused = _refusal(AdmissionRefused("egress_bytes", "free_limit_reached"))

    assert refused.status_code == 402
    assert refused.detail["code"] == "free_limit_reached"
    assert refused.detail["resource"] == "egress"
    assert _refusal(AdmissionRefused("egress_bytes")).status_code == 429


def test_free_compute_refusal_is_a_402_with_the_free_message(monkeypatch):
    from backend.modules.metering import compute_reservation
    from backend.modules.metering.admission import AdmissionRefused

    def refuse(*_args, **_kwargs):
        raise AdmissionRefused("compute_ms", "free_limit_reached")

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(compute_reservation, "get_control_session", _Session)
    monkeypatch.setattr(compute_reservation, "admit_scoped_resources", refuse)
    with pytest.raises(compute_reservation.ComputeRefused) as refused:
        compute_reservation.reserve_compute(
            tenant_id=None,
            project_id=None,
            compute_ms=1,
            operation_id=uuid.uuid4(),
            kind="inference",
            details={},
        )

    assert refused.value.status_code == 402
    assert refused.value.code == "free_limit_reached"
    assert refused.value.message.startswith("Your free workspace used this month's computing")


def test_free_wait_label_names_the_upgrade():
    from backend.workers.resource_metering import FREE_WAIT_LABEL, free_wait_message

    assert FREE_WAIT_LABEL == "Waiting for an upgrade"
    assert "storage" in free_wait_message("storage_bytes")
    assert "computing time" in free_wait_message("compute_ms")
    assert "data transfer" in free_wait_message("egress_bytes")


def test_customer_only_ai_cannot_include_lodge_funded_usage():
    with pytest.raises(ValidationError, match="Customer-only"):
        AIFundingPolicy(mode="customer_only", included_monthly_usd=5)


def test_projection_scales_counted_usage_but_not_capacity():
    from backend.modules.billing.summary import _projected_microusd

    compute = {
        "kind": "usage",
        "metric": "compute_ms",
        "billed": True,
        "used_units": 15.0,
        "included_units": 20.0,
        "overage_usd_per_unit": 0.30,
        "amount_microusd": 0,
    }
    storage = {**compute, "metric": "storage_bytes", "used_units": 12.0, "included_units": 10.0}
    storage["overage_usd_per_unit"] = 0.10
    half = Decimal("0.5")

    assert _projected_microusd(compute, half) == 3_000_000  # 30 h projected, 10 over
    assert _projected_microusd(storage, half) == 200_000  # average already, 2 GiB over
    assert _projected_microusd({**compute, "billed": False}, half) == 0


def test_stripe_outcome_reads_attempts_on_open_invoices():
    from backend.modules.billing.payments import outcome_of

    assert outcome_of({"status": "open", "attempt_count": 0}) == "open"
    assert outcome_of({"status": "open", "attempt_count": 2}) == "payment_failed"
    assert outcome_of({"status": "paid"}) == "paid"
    assert outcome_of({"status": "uncollectible"}) == "uncollectible"
    assert outcome_of({"status": "void"}) == "void"


def test_only_https_invoice_pages_are_stored():
    from backend.modules.billing.payments import _https_url

    assert (
        _https_url("https://invoice.stripe.com/i/acct_1/x")
        == "https://invoice.stripe.com/i/acct_1/x"
    )
    assert _https_url("javascript:alert(1)") is None
    assert _https_url("http://invoice.stripe.com/i") is None
    assert _https_url(None) is None
