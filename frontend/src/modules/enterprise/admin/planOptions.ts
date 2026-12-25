/** The self-serve plans as `GET /billing/self` compares them. */

/** The paid self-serve plans an organization can switch or upgrade to. */
export type PlanKey = "starter" | "growth";
/** Every self-serve plan, including the permanent Free plan new organizations start on. */
export type SelfServePlanKey = PlanKey | "free";
export type BillingInterval = "month" | "year";
export type PlanFeature =
  | "sso"
  | "scim"
  | "audit_log"
  | "audit_streaming"
  | "compliance";

/** One self-serve plan as ``GET /billing/self`` compares it. */
export interface PlanOption {
  plan: SelfServePlanKey;
  name: string;
  monthly_usd: number;
  yearly_usd: number;
  max_users: number;
  /** Null when the plan sets no project limit. */
  max_projects: number | null;
  max_concurrent_jobs: number | null;
  compute_hours: number;
  files_gib: number;
  database_gib: number;
  features: PlanFeature[];
}

/** A paid plan, the only kind the plan cards offer to switch or upgrade to. */
export type PaidPlanOption = PlanOption & { plan: PlanKey };

export function paidPlanOptions(
  options: readonly PlanOption[],
): PaidPlanOption[] {
  return options.filter(
    (option): option is PaidPlanOption => option.plan !== "free",
  );
}

/** Whole-dollar USD, as the plan cards and billing summary show prices. */
export const WHOLE_USD = {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
} as const satisfies Intl.NumberFormatOptions;

/** Months a yearly price saves against twelve monthly ones, when every plan agrees. */
export function yearlyMonthsFree(
  options: readonly PlanOption[],
): number | null {
  const saved = options.map((o) =>
    o.monthly_usd > 0 ? Math.round(12 - o.yearly_usd / o.monthly_usd) : 0,
  );
  const first = saved[0];
  return first && first > 0 && saved.every((value) => value === first)
    ? first
    : null;
}
