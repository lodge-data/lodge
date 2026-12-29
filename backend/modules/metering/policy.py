"""Validated tenant resource policy, independent of seat and project entitlements."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ResourceMetric = Literal[
    "api_calls",
    "compute_ms",
    "cpu_ms",
    "storage_bytes",
    "database_bytes",
    "egress_bytes",
    "external_provider_requests",
    "realtime_messages",
    "realtime_connection_ms",
    "storage_operations",
]

#: The refusal reason for work past one of the Free plan's hard allowances.
FREE_LIMIT_REACHED = "free_limit_reached"
#: The refusal reason for work past one of a Growth trial's hard allowances.
#: Clients see the same ``free_limit_reached`` 402, worded for the trial.
TRIAL_LIMIT_REACHED = "trial_limit_reached"
#: Every refusal an upgrade lifts: answered with the ``free_limit_reached`` 402.
HARD_PLAN_LIMITS: frozenset[str] = frozenset({FREE_LIMIT_REACHED, TRIAL_LIMIT_REACHED})

# The unit an overage price is quoted in, as (label, native quantity per unit).
# Capacity metrics are priced per unit-month of their time-weighted average.
BILLING_UNITS: dict[str, tuple[str, int]] = {
    "api_calls": ("1,000 requests", 1_000),
    "compute_ms": ("vCPU-hour", 3_600_000),
    "cpu_ms": ("CPU-hour", 3_600_000),
    "storage_bytes": ("GiB-month", 1024**3),
    "database_bytes": ("GiB-month", 1024**3),
    "egress_bytes": ("GiB", 1024**3),
    "external_provider_requests": ("1,000 requests", 1_000),
    "realtime_messages": ("100,000 messages", 100_000),
    "realtime_connection_ms": ("connection-hour", 3_600_000),
    "storage_operations": ("100,000 operations", 100_000),
}


class IncludedAIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)


class AIFundingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    # ``customer_only``: every AI request (chat, agents, extraction, judge,
    # embeddings, web tools) runs on the tenant's own provider keys. A missing
    # key refuses the request; Lodge credentials are never used.
    mode: Literal["funded", "customer_only"] = "funded"
    included_monthly_usd: float = Field(ge=0)
    # None preserves existing unrestricted plans; [] funds no models.
    included_models: list[IncludedAIModel] | None = Field(default=None, max_length=200)
    # ``bill`` keeps Lodge-funded AI running past the included amount and
    # invoices the excess at recorded cost.
    after_allowance: Literal["pause", "customer_key", "bill"] = "pause"
    customer_provider: (
        Literal[
            "openai",
            "anthropic",
            "google_ai_studio",
            "xai",
            "mistral",
            "deepseek",
            "minimax",
            "openrouter",
            "azure_openai",
            "custom",
        ]
        | None
    ) = None
    customer_model: str | None = Field(default=None, min_length=1, max_length=128)
    # An admission estimate, never an output limit. Actual usage settles after
    # completion and Lodge absorbs overrun on calls it has already accepted.
    request_reservation_usd: float = Field(default=0.10, gt=0)
    # The one chat model every AI workload of the tenant runs on (chat, agents,
    # research, the resolution judge, vision work), so nothing falls outside
    # the included models. Set by an AI credit grant. None leaves each workload
    # on its own configured model.
    agent_model: IncludedAIModel | None = None

    @model_validator(mode="after")
    def validate_customer_route(self) -> AIFundingPolicy:
        if self.mode == "customer_only":
            if self.included_monthly_usd != 0 or self.included_models:
                raise ValueError("Customer-only AI cannot include Lodge-funded usage")
            if self.agent_model is not None:
                raise ValueError("Customer-only AI cannot pin a Lodge-funded model")
            return self
        if self.agent_model is not None and not any(
            (item.provider, item.model) == (self.agent_model.provider, self.agent_model.model)
            for item in self.included_models or []
        ):
            raise ValueError("The pinned model must be one of the included models")
        if self.included_models is not None:
            routes = [(item.provider, item.model) for item in self.included_models]
            if len(routes) != len(set(routes)):
                raise ValueError("Included models must be unique")
        if (
            self.included_models is None
            and self.after_allowance == "customer_key"
            and not (self.customer_provider and self.customer_model)
        ):
            raise ValueError("Customer-funded AI requires a provider and model")
        return self


class SMSFundingPolicy(BaseModel):
    """Text messages Lodge pays for on its own Twilio account for one tenant.

    Absent means the tenant sends only through Twilio accounts it connects
    itself. ``pause`` refuses Lodge-funded sends once the included amount is
    committed; ``bill`` keeps sending and invoices the excess at Twilio's cost.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    included_monthly_usd: float = Field(ge=0)
    after_allowance: Literal["pause", "bill"] = "pause"
    # An admission estimate per message segment, settled to Twilio's reported
    # price once Twilio prices the message.
    reservation_usd_per_segment: float = Field(default=0.02, gt=0, le=1)


class ResourceAllowance(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    metric: ResourceMetric
    limit: int = Field(ge=0)
    period: Literal["hourly", "daily", "monthly", "total"] = "monthly"
    # Priced in ``BILLING_UNITS[metric]``. A priced allowance is a soft cap:
    # admission continues past ``limit`` and the invoice bills the excess.
    # Unpriced allowances keep refusing work once exhausted.
    overage_usd_per_unit: float | None = Field(default=None, ge=0)

    @property
    def billed(self) -> bool:
        return self.overage_usd_per_unit is not None

    @model_validator(mode="after")
    def physical_capacity_period(self) -> ResourceAllowance:
        if self.metric in {"storage_bytes", "database_bytes"}:
            self.period = "total"
        if self.billed and self.period not in {"monthly", "total"}:
            raise ValueError("Only monthly or capacity allowances can carry an overage price")
        return self


class BillingPolicy(BaseModel):
    """The recurring charge on a tenant's monthly invoice."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    monthly_price_usd: float = Field(ge=0)


class ResourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowances: list[ResourceAllowance] = Field(default_factory=list)
    max_concurrent_requests: int | None = Field(default=None, ge=0)
    #: In-flight requests of one API key. A key's requests take slots from a
    #: lane of their own instead of from ``max_concurrent_requests``, so one
    #: integration cannot drain the slots the tenant's people need. ``None``
    #: gives each key the same ceiling as ``max_concurrent_requests``.
    max_concurrent_requests_per_api_key: int | None = Field(default=None, ge=0)
    max_concurrent_jobs: int | None = Field(default=None, ge=0)
    max_concurrent_connections: int | None = Field(default=None, ge=0)
    #: The Free plan's policy: its allowances are hard, and exhausting one
    #: asks the organization to upgrade (``free_limit_reached``) instead of
    #: naming an administrator.
    free: bool = False
    #: A cardless Growth trial's policy: hard like Free's (``free`` is set
    #: too), and a refusal is worded for the trial (``trial_limit_reached``).
    growth_trial: bool = False

    @property
    def exhausted_reason(self) -> str:
        """The ``AdmissionRefused`` reason when one of these allowances is used up."""
        if self.growth_trial:
            return TRIAL_LIMIT_REACHED
        return FREE_LIMIT_REACHED if self.free else "allowance_exhausted"

    @model_validator(mode="after")
    def unique_allowances(self) -> ResourcePolicy:
        scopes = [(item.metric, item.period) for item in self.allowances]
        if len(scopes) != len(set(scopes)):
            raise ValueError("Each resource and period may have only one allowance")
        return self

    @model_validator(mode="after")
    def trial_allowances_are_hard(self) -> ResourcePolicy:
        if self.growth_trial and not self.free:
            raise ValueError("A Growth trial's allowances are hard: set free as well")
        return self

    def requires_realtime_service(self) -> bool:
        """Whether enforcing this policy needs the trusted realtime service.

        Collaboration limits are counted by the realtime server and reported
        under the shared service token. Admission refuses every collaboration
        connection it cannot meter, so a policy carrying one of these limits
        makes the token a hard dependency of collaborative documents.
        """
        return self.max_concurrent_connections is not None or any(
            allowance.metric.startswith("realtime_") for allowance in self.allowances
        )


REALTIME_SERVICE_UNCONFIGURED = (
    "Collaboration limits need the realtime service token, and this deployment "
    "has none. Set LODGE_REALTIME_SERVICE_TOKEN for the API and realtime "
    "services (openssl rand -hex 32), restart them, then set these limits."
)


class RealtimeServiceNotConfigured(ValueError):
    """A collaboration limit was set on a deployment that cannot enforce it."""


def refuse_unenforceable_realtime_limits(
    previous: ResourcePolicy | None, updated: ResourcePolicy | None
) -> None:
    """Refuse to start requiring a realtime service token the deployment lacks.

    Without the token every collaboration connection for the policy's scope is
    refused, so storing such a policy silently breaks spreadsheets, documents,
    and every other collaborative workspace. A policy that already required it
    is left writable, so an operator can still edit the rest of the settings
    (or clear the limits) while the deployment is being fixed; the runtime
    gate reports that state loudly.
    """
    from backend.config import settings

    if settings.realtime_service_token:
        return
    if updated is None or not updated.requires_realtime_service():
        return
    if previous is not None and previous.requires_realtime_service():
        return
    raise RealtimeServiceNotConfigured(REALTIME_SERVICE_UNCONFIGURED)
