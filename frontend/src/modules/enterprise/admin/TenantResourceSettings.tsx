import { TenantAIFundingSummary } from "./TenantAIFundingSummary";
import { useState } from "react";
import {
  defineSourceText,
  localizeText,
  useI18n,
} from "@/lib/i18n";
import { PROVIDER_OPTIONS } from "@/modules/admin/providerOptions";
import { CAPACITY_METRICS, RESOURCE_METRICS } from "./resourceMetrics";

export interface AIFundingPolicy {
  /** ``customer_only`` runs every AI call on the tenant's own keys. */
  mode?: "funded" | "customer_only";
  included_monthly_usd: number;
  included_models?: { provider: string; model: string }[] | null;
  after_allowance: "pause" | "customer_key" | "bill";
  customer_provider: string | null;
  customer_model: string | null;
  request_reservation_usd: number;
  /** Set by an AI credit grant: every AI workload runs on this model. */
  agent_model?: { provider: string; model: string } | null;
}

/** ``overage_usd_per_unit`` (priced per the metric's ``billingUnit``) makes
 *  the allowance a soft cap billed past ``limit``; absent means hard cap. */
export interface ResourceAllowance {
  metric: string;
  limit: number;
  period: string;
  overage_usd_per_unit?: number | null;
}

export interface ResourcePolicy {
  allowances: ResourceAllowance[];
  max_concurrent_requests: number | null;
  /** Requests one API key may have in flight; blank gives each key the
   *  concurrent-request ceiling. Keys draw from their own lane. */
  max_concurrent_requests_per_api_key?: number | null;
  max_concurrent_jobs: number | null;
  max_concurrent_connections?: number | null;
}

const CONCURRENCY_FIELD_LABELS = {
  max_concurrent_requests: defineSourceText("Concurrent requests"),
  max_concurrent_requests_per_api_key: defineSourceText(
    "Concurrent requests per API key",
  ),
  max_concurrent_jobs: defineSourceText("Concurrent jobs"),
  max_concurrent_connections: defineSourceText(
    "Concurrent collaboration connections",
  ),
} as const;

const inputClass =
  "min-w-0 rounded border border-border bg-background px-2 py-1 text-sm";

export function ResourceReadiness({
  readiness,
}: {
  readiness?: { tenant_storage: boolean; realtime_service: boolean };
}) {
  const { t: i18nT } = useI18n();
  if (!readiness) return null;
  return (
    <div className="space-y-1 text-xs text-muted-foreground">
      {!readiness.tenant_storage && (
        <p>
          {i18nT(
            "Tenant storage limits require storage migration and tenant scoping. Until then, a configured tenant storage cap blocks new writes.",
          )}
        </p>
      )}
      {!readiness.realtime_service && (
        <p>
          {i18nT(
            "Collaboration limits require a matching service secret in the API and realtime deployment configuration.",
          )}
        </p>
      )}
    </div>
  );
}

export function TenantResourceSettings(props: {
  onConfigureFunding?: () => void;
  monthlyPrice: number | null;
  onMonthlyPrice: (value: number | null) => void;
  funding: AIFundingPolicy | null;
  policy: ResourcePolicy | null;
  defaultPolicy?: ResourcePolicy | null;
  onFunding: (value: AIFundingPolicy | null) => void;
  onPolicy: (value: ResourcePolicy | null) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-4">
      <label className="flex items-center justify-between gap-3 text-sm">
        <span>{i18nT("Monthly price (USD)")}</span>
        <input
          className={`${inputClass} w-32`}
          type="number"
          min="0"
          step="any"
          aria-label={i18nT("Monthly price (USD)")}
          value={props.monthlyPrice ?? ""}
          onChange={(event) =>
            props.onMonthlyPrice(
              event.target.value === "" ? null : Number(event.target.value),
            )
          }
        />
      </label>
      {props.onConfigureFunding ? (
        <TenantAIFundingSummary
          funding={props.funding}
          onConfigure={props.onConfigureFunding}
          onInherit={() => props.onFunding(null)}
        />
      ) : (
        <AIFundingSettings
          funding={props.funding}
          onFunding={props.onFunding}
          inherited
        />
      )}
      <ResourcePolicySettings
        policy={props.policy}
        defaultPolicy={props.defaultPolicy}
        onPolicy={props.onPolicy}
        inherited
      />
    </div>
  );
}

export function AIFundingSettings({
  funding,
  onFunding,
  inherited = false,
}: {
  funding: AIFundingPolicy | null;
  onFunding: (value: AIFundingPolicy | null) => void;
  inherited?: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <section className="space-y-3" aria-label={i18nT("AI funding")}>
      <label className="flex items-center justify-between gap-3 text-sm">
        <span>{i18nT("Included AI budget per month (USD)")}</span>
        <input
          className={`${inputClass} w-32`}
          type="number"
          min="0"
          step="any"
          aria-label={i18nT("Included AI budget per month (USD)")}
          value={funding?.included_monthly_usd ?? ""}
          onChange={(event) =>
            onFunding(
              event.target.value === ""
                ? null
                : {
                    after_allowance: "pause",
                    customer_provider: null,
                    customer_model: null,
                    request_reservation_usd: 0.1,
                    ...funding,
                    included_monthly_usd: Number(event.target.value),
                  },
            )
          }
        />
      </label>
      {inherited && funding === null && (
        <p className="text-xs text-muted-foreground">
          {i18nT("Using deployment AI defaults")}
        </p>
      )}
      {funding && (
        <>
          <label className="flex items-center justify-between gap-3 text-sm">
            {i18nT("Estimated cost reserved per AI request (USD)")}
            <input
              type="number"
              min="0.000001"
              step="any"
              className={`${inputClass} w-32`}
              value={funding.request_reservation_usd}
              onChange={(event) =>
                onFunding({
                  ...funding,
                  request_reservation_usd: Number(event.target.value),
                })
              }
            />
          </label>
          <label className="flex items-center justify-between gap-3 text-sm">
            <span>{i18nT("After the included allowance")}</span>
            <select
              className={inputClass}
              value={funding.after_allowance}
              onChange={(event) =>
                onFunding({
                  ...funding,
                  after_allowance: event.target
                    .value as AIFundingPolicy["after_allowance"],
                })
              }
            >
              <option value="pause">{i18nT("Pause new AI requests")}</option>
              <option value="customer_key">
                {i18nT("Use tenant API credentials")}
              </option>
              <option value="bill">{i18nT("Bill at cost")}</option>
            </select>
          </label>
          {funding.after_allowance === "customer_key" && (
            <div className="grid grid-cols-2 gap-2">
              <label className="flex min-w-0 flex-col gap-1 text-xs">
                {i18nT("Customer-funded provider")}
                <select
                  required
                  className={inputClass}
                  value={funding.customer_provider ?? ""}
                  onChange={(event) =>
                    onFunding({
                      ...funding,
                      customer_provider: event.target.value || null,
                    })
                  }
                >
                  <option value="">{i18nT("Select provider")}</option>
                  {PROVIDER_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {localizeText(option.label)}
                    </option>
                  ))}
                  <option value="google_ai_studio">
                    {i18nT("Google AI Studio")}
                  </option>
                  <option value="openrouter">{i18nT("OpenRouter")}</option>
                  <option value="azure_openai">{i18nT("Azure OpenAI")}</option>
                  <option value="custom">{i18nT("Custom")}</option>
                </select>
              </label>
              <label className="flex min-w-0 flex-col gap-1 text-xs">
                {i18nT("Customer-funded model")}
                <input
                  required
                  className={inputClass}
                  value={funding.customer_model ?? ""}
                  onChange={(event) =>
                    onFunding({
                      ...funding,
                      customer_model: event.target.value || null,
                    })
                  }
                />
              </label>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export function ResourcePolicySettings({
  policy,
  defaultPolicy,
  onPolicy,
  inherited = false,
  priced = true,
}: {
  policy: ResourcePolicy | null;
  defaultPolicy?: ResourcePolicy | null;
  onPolicy: (value: ResourcePolicy | null) => void;
  inherited?: boolean;
  /** Tenant policies can bill overage; the deployment ceiling is always a hard cap. */
  priced?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [period, setPeriod] = useState("monthly");
  const current = policy ??
    defaultPolicy ?? {
      allowances: [],
      max_concurrent_requests: null,
      max_concurrent_requests_per_api_key: null,
      max_concurrent_jobs: null,
      max_concurrent_connections: null,
    };
  return (
    <section className="space-y-3" aria-label={i18nT("Resource limits")}>
      {inherited && (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={policy === null}
            onChange={(event) =>
              onPolicy(event.target.checked ? null : current)
            }
          />
          {i18nT("Use deployment defaults")}
        </label>
      )}
      <label className="flex items-center justify-between gap-3 text-sm">
        {i18nT("Allowance period")}
        <select
          className={inputClass}
          value={period}
          onChange={(event) => setPeriod(event.target.value)}
        >
          <option value="hourly">{i18nT("Hourly")}</option>
          <option value="daily">{i18nT("Daily")}</option>
          <option value="monthly">{i18nT("Monthly")}</option>
          <option value="total">{i18nT("Lifetime")}</option>
        </select>
      </label>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th className="py-1">{i18nT("Resource")}</th>
            <th>{i18nT("Allowance")}</th>
            {priced && <th>{i18nT("Overage price (USD)")}</th>}
          </tr>
        </thead>
        <tbody>
          {RESOURCE_METRICS.map(({ metric, label, unit, billingUnit }) => {
            const rowPeriod = CAPACITY_METRICS.has(metric) ? "total" : period;
            const allowance = current.allowances.find(
              (item) => item.metric === metric && item.period === rowPeriod,
            );
            const setAllowance = (next: ResourceAllowance | null) =>
              onPolicy({
                ...current,
                allowances: [
                  ...current.allowances.filter((item) => item !== allowance),
                  ...(next ? [next] : []),
                ],
              });
            const priceLabel = i18nT("Overage price (USD per {value0})", {
              value0: localizeText(billingUnit),
            });
            return (
              <tr key={metric} className="border-t border-border">
                <td className="py-2">{localizeText(label)}</td>
                <td>
                  <input
                    className={`${inputClass} w-32`}
                    aria-label={localizeText(label)}
                    type="number"
                    min="0"
                    step={unit === 1 ? "1" : "any"}
                    value={allowance ? allowance.limit / unit : ""}
                    onChange={(event) =>
                      setAllowance(
                        event.target.value === ""
                          ? null
                          : {
                              ...allowance,
                              metric,
                              period: rowPeriod,
                              limit: Math.round(
                                Number(event.target.value) * unit,
                              ),
                            },
                      )
                    }
                  />
                </td>
                {priced && (
                  <td className="whitespace-nowrap">
                    {/* Only monthly and capacity allowances can be priced. */}
                    <input
                      className={`${inputClass} w-24`}
                      aria-label={priceLabel}
                      placeholder={i18nT("Hard cap")}
                      type="number"
                      min="0"
                      step="any"
                      disabled={
                        !allowance ||
                        (period !== "monthly" && !CAPACITY_METRICS.has(metric))
                      }
                      value={allowance?.overage_usd_per_unit ?? ""}
                      onChange={(event) =>
                        allowance &&
                        setAllowance({
                          ...allowance,
                          overage_usd_per_unit:
                            event.target.value === ""
                              ? null
                              : Number(event.target.value),
                        })
                      }
                    />
                    <span className="ml-1 text-xs text-muted-foreground">
                      {i18nT("per {value0}", {
                        value0: localizeText(billingUnit),
                      })}
                    </span>
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {(
        [
          "max_concurrent_requests",
          "max_concurrent_requests_per_api_key",
          "max_concurrent_jobs",
          "max_concurrent_connections",
        ] as const
      ).map((field) => (
        <label
          key={field}
          className="flex items-center justify-between gap-3 text-sm"
        >
          <span>{i18nT(CONCURRENCY_FIELD_LABELS[field])}</span>
          <input
            className={`${inputClass} w-32`}
            type="number"
            min="0"
            step="1"
            aria-label={i18nT(CONCURRENCY_FIELD_LABELS[field])}
            value={current[field] ?? ""}
            onChange={(event) =>
              onPolicy({
                ...current,
                [field]:
                  event.target.value === "" ? null : Number(event.target.value),
              })
            }
          />
        </label>
      ))}
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Blank limits are unset. Accepted responses finish in full; their final cost can exceed the remaining allowance.",
        )}
      </p>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Priced allowances keep working past the limit and bill the excess; unpriced ones stop work.",
        )}
      </p>
    </section>
  );
}
