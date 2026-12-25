"""The self-serve plans: the allowances each plan's price includes.

A plan bundles included AI funding, the resource policy, and the seat and
project caps. Billing applies one when an organization starts on Free or its
subscription changes; the organization then carries plain settings. Not the
``deployment_plan`` feature tier (business or enterprise), which gates surfaces
for the whole deployment.

A self-hosted deployment uses none of these: without billing configured, no
organization is put on a plan.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.modules.metering.policy import AIFundingPolicy, ResourceAllowance, ResourcePolicy

GIB = 1024**3
HOUR_MS = 3_600_000


class PlanPreset(BaseModel):
    """A self-serve plan (``Tenant.plan``), applied by billing.

    Lodge pays for no AI (``customer_only``). A paid plan's included monthly
    compute, database storage, file storage and egress are priced allowances:
    usage continues past them and is invoiced in arrears at list price, up to
    the organization's spend cap. Free's are hard limits instead. Everything
    else is protected by concurrency caps instead of a price. ``max_projects``
    None leaves projects unlimited. ``monthly_price_usd`` and
    ``yearly_price_usd`` are the platform fee, which Stripe charges as a
    subscription (``backend.modules.billing.plans``); Free has none.
    """

    model_config = ConfigDict(frozen=True)

    key: str
    name: str
    monthly_price_usd: int
    ai_funding: AIFundingPolicy
    resources: ResourcePolicy
    max_projects: int | None = Field(default=None, ge=1)
    max_users: int = Field(ge=1)
    yearly_price_usd: int = Field(ge=0)

    def tenant_settings(self) -> dict[str, Any]:
        """The plan-owned keys of a self-serve organization's ``settings_json``.

        ``max_projects`` is always present so applying a plan with unlimited
        projects replaces an earlier plan's cap.
        """
        return {
            "max_users": self.max_users,
            "max_projects": self.max_projects,
            "ai_funding": self.ai_funding.model_dump(mode="json"),
            "resources": self.resources.model_dump(mode="json"),
        }


CUSTOMER_ONLY_AI = AIFundingPolicy(mode="customer_only", included_monthly_usd=0, included_models=[])
LIST_PRICE_USD = {
    "compute_ms": 0.30,
    "database_bytes": 0.50,
    "storage_bytes": 0.10,
    "egress_bytes": 0.15,
}


def _plan_resources(
    *,
    compute_hours: int,
    database_bytes: int,
    files_gib: int,
    egress_gib: int,
    max_concurrent_jobs: int,
    free: bool = False,
    growth_trial: bool = False,
) -> ResourcePolicy:
    """A plan's monthly allowances: priced (soft) on a paid plan, hard on Free and in a trial."""
    hard = free or growth_trial

    def price(metric: str) -> float | None:
        return None if hard else LIST_PRICE_USD[metric]

    return ResourcePolicy(
        allowances=[
            ResourceAllowance(
                metric="compute_ms",
                limit=compute_hours * HOUR_MS,
                overage_usd_per_unit=price("compute_ms"),
            ),
            ResourceAllowance(
                metric="database_bytes",
                limit=database_bytes,
                period="total",
                overage_usd_per_unit=price("database_bytes"),
            ),
            ResourceAllowance(
                metric="storage_bytes",
                limit=files_gib * GIB,
                period="total",
                overage_usd_per_unit=price("storage_bytes"),
            ),
            ResourceAllowance(
                metric="egress_bytes",
                limit=egress_gib * GIB,
                overage_usd_per_unit=price("egress_bytes"),
            ),
        ],
        max_concurrent_requests=20,
        max_concurrent_requests_per_api_key=10,
        max_concurrent_jobs=max_concurrent_jobs,
        max_concurrent_connections=20,
        free=hard,
        growth_trial=growth_trial,
    )


#: Lodge-paid AI a Free organization gets each month, on one included model.
FREE_AI_MONTHLY_USD = 5.0

#: The permanent Free plan every new self-serve organization starts on. Its
#: allowances are hard: work past one is refused or waits
#: (``free_limit_reached``), never billed. Lodge pays for no AI here either;
#: the monthly AI credit is a separate funding policy that
#: ``backend.modules.billing.free_plan.start_free_plan`` grants.
FREE_PRESET = PlanPreset(
    key="free",
    name="Free",
    monthly_price_usd=0,
    yearly_price_usd=0,
    ai_funding=CUSTOMER_ONLY_AI,
    resources=_plan_resources(
        compute_hours=5,
        database_bytes=GIB // 2,
        files_gib=2,
        egress_gib=2,
        max_concurrent_jobs=1,
        free=True,
    ),
    max_projects=2,
    max_users=3,
)

STARTER_PRESET = PlanPreset(
    key="starter",
    name="Starter",
    monthly_price_usd=29,
    yearly_price_usd=290,
    ai_funding=CUSTOMER_ONLY_AI,
    resources=_plan_resources(
        compute_hours=20,
        database_bytes=2 * GIB,
        files_gib=10,
        egress_gib=10,
        max_concurrent_jobs=2,
    ),
    max_projects=3,
    max_users=5,
)

GROWTH_PRESET = PlanPreset(
    key="growth",
    name="Growth",
    monthly_price_usd=149,
    yearly_price_usd=1_490,
    ai_funding=CUSTOMER_ONLY_AI,
    resources=_plan_resources(
        compute_hours=100,
        database_bytes=10 * GIB,
        files_gib=50,
        egress_gib=50,
        max_concurrent_jobs=5,
    ),
    max_projects=None,
    max_users=25,
)

#: Days a cardless Growth trial lasts.
GROWTH_TRIAL_DAYS = 14

#: A cardless Growth trial (``Tenant.plan`` ``growth`` while ``trialing`` with
#: no subscription): Growth's features, seats, projects and allowances, but
#: every allowance is a hard limit, so the trial is never billed. AI is funded
#: by the same monthly credit as Free
#: (``backend.modules.billing.growth_trial.start_growth_trial``).
GROWTH_TRIAL_PRESET = GROWTH_PRESET.model_copy(
    update={
        "resources": _plan_resources(
            compute_hours=100,
            database_bytes=10 * GIB,
            files_gib=50,
            egress_gib=50,
            max_concurrent_jobs=5,
            growth_trial=True,
        ),
    }
)

#: The plans an organization pays for with a subscription (Stripe or a marketplace).
PAID_PLAN_PRESETS: dict[str, PlanPreset] = {"starter": STARTER_PRESET, "growth": GROWTH_PRESET}
#: Every self-serve plan (``Tenant.plan``), Free included.
PLAN_PRESETS: dict[str, PlanPreset] = {"free": FREE_PRESET, **PAID_PLAN_PRESETS}


def held_to_allowance(preset: PlanPreset) -> PlanPreset:
    """``preset`` with every allowance unpriced: usage stops at the allowance.

    A plan billed by a marketplace is a flat fee the marketplace charges, and
    Lodge invoices nothing on top of it, so its allowances are hard limits.
    They are refused as ``allowance_exhausted``, not as Free's, because the
    organization is on the paid plan.
    """
    resources = preset.resources.model_copy(
        update={
            "allowances": [
                allowance.model_copy(update={"overage_usd_per_unit": None})
                for allowance in preset.resources.allowances
            ]
        }
    )
    return preset.model_copy(update={"resources": resources})


#: The default monthly spend cap on usage above a plan's allowance.
DEFAULT_SPEND_CAP_USD = Decimal(100)
