import { IconAlertTriangle } from "@tabler/icons-react";

import { BILLING_PAGE, UPGRADE_LABEL, openUpgrade } from "@/api/planRefusal";
import { onGrowthTrial } from "@/components/layout/growthTrial";
import { usePolledGet } from "@/hooks/usePolledGet";
import { sourceText, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

export interface LimitUsage {
  used: number;
  /** Null when the plan sets no limit. */
  limit: number | null;
}

/** Wire shape of `GET /billing/self/limits`. */
export interface OwnPlanLimits {
  plan: string;
  billing_state: string;
  /** False for an enterprise organization, whose caps are set by contract. */
  self_serve: boolean;
  users: LimitUsage;
  projects: LimitUsage;
  concurrent_jobs: LimitUsage;
}

export type PlanLimitResource = "users" | "projects";

/** The organization's usage against its plan limits, read while `enabled`. */
export function usePlanLimits(enabled = true): OwnPlanLimits | null {
  return usePolledGet<OwnPlanLimits>(
    enabled ? "/billing/self/limits" : null,
    null,
  ).data;
}

/** Whether usage has reached its limit. An unlimited resource never does. */
export function isFull({ used, limit }: LimitUsage): boolean {
  return limit !== null && used >= limit;
}

/** Whether a self-serve organization has no room left for another `resource`. */
export function atPlanLimit(
  limits: OwnPlanLimits | null,
  resource: PlanLimitResource,
): boolean {
  if (!limits?.self_serve) return false;
  return isFull(limits[resource]);
}

/** "Free plan", "Starter plan", "Growth plan" or "Growth trial": how the
 *  copy names the limit's source. */
function planPhrase(
  limits: OwnPlanLimits,
  i18nT: (message: string, values?: Record<string, string | number>) => string,
): string {
  if (limits.plan === "free") return i18nT("Free plan");
  if (onGrowthTrial(limits.plan, limits.billing_state)) {
    return i18nT("Growth trial");
  }
  return limits.plan === "growth"
    ? i18nT("Growth plan")
    : i18nT("Starter plan");
}

/**
 * The plan's limit for `resource` where an addition can be refused, with the
 * way to raise it once the organization is at it. Renders nothing for an
 * enterprise organization or an unlimited resource, and on the Free plan
 * nothing until the limit is reached.
 */
export function PlanLimitNotice({
  limits,
  resource,
  className,
}: {
  limits: OwnPlanLimits | null;
  resource: PlanLimitResource;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  if (!limits?.self_serve) return null;
  const { used, limit } = limits[resource];
  if (limit === null) return null;
  const full = isFull(limits[resource]);
  const free = limits.plan === "free";
  if (free && !full) return null;
  const trial = onGrowthTrial(limits.plan, limits.billing_state);
  const plan = planPhrase(limits, i18nT);
  const usage =
    resource === "users"
      ? i18nT("{value0} of {value1} users on the {value2}.", {
          value0: used,
          value1: limit,
          value2: plan,
        })
      : i18nT("{value0} of {value1} projects on the {value2}.", {
          value0: used,
          value1: limit,
          value2: plan,
        });
  const raise = free
    ? resource === "users"
      ? i18nT(
          "This free workspace has every user the Free plan includes. An administrator can upgrade to add more.",
        )
      : i18nT(
          "This free workspace has every project the Free plan includes. An administrator can upgrade to add more.",
        )
    : trial
      ? resource === "users"
        ? i18nT(
            "This organization has every user the Growth trial includes. An administrator can choose a plan to add more.",
          )
        : i18nT(
            "This organization has every project the Growth trial includes. An administrator can choose a plan to add more.",
          )
      : resource === "users"
        ? i18nT(
            "This organization has every user its plan includes. An administrator can change the plan to add more.",
          )
        : i18nT(
            "This organization has every project its plan includes. An administrator can change the plan to add more.",
          );

  return (
    <div
      role={full ? "status" : undefined}
      data-testid={`plan-limit-${resource}`}
      className={cn(
        "flex flex-col gap-1 rounded-md border px-3 py-2 text-xs",
        full
          ? "border-amber-500/40 bg-amber-500/10 text-foreground"
          : "border-border text-muted-foreground",
        className,
      )}
    >
      <span className="flex items-center gap-1.5">
        {full ? (
          <IconAlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
        ) : null}
        {usage}
      </span>
      {full ? (
        <>
          <span>{raise}</span>
          <OpenBillingLink />
        </>
      ) : null}
    </div>
  );
}

/** The "Upgrade" link every plan limit offers. It opens the plan picker in
 *  place when this person can change the plan, and Billing & Usage
 *  otherwise. A plain link underneath, so it works in surfaces rendered
 *  outside the router (setup cards). */
export function OpenBillingLink({ className }: { className?: string }) {
  const { t: i18nT } = useI18n();
  return (
    <a
      href={BILLING_PAGE}
      onClick={(event) => {
        event.preventDefault();
        openUpgrade();
      }}
      data-testid="open-billing"
      className={cn("w-fit font-medium text-foreground underline", className)}
    >
      {i18nT(sourceText(UPGRADE_LABEL))}
    </a>
  );
}
