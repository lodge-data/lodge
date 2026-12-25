import { IconCheck, IconMinus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { LODGE_CONTACT_EMAIL } from "@/lib/lodgeContact";
import {
  defineText,
  localizeText,
  useI18n,
  type LocalizedText,
} from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  WHOLE_USD,
  yearlyMonthsFree,
  type BillingInterval,
  type PaidPlanOption,
  type PlanFeature,
  type PlanKey,
  type SelfServePlanKey,
} from "./planOptions";
import type { PendingPlanAction } from "./TenantPlanCard";

const FEATURE_LABELS: Record<PlanFeature, LocalizedText> = {
  sso: defineText("Single sign-on (SAML, OIDC)"),
  scim: defineText("SCIM provisioning"),
  audit_log: defineText("Audit log"),
  audit_streaming: defineText("Audit event streaming"),
  compliance: defineText("Compliance suite"),
};

/** What Enterprise adds, as the pricing page states it. */
const ENTERPRISE_LINES: LocalizedText[] = [
  defineText("Compliance suite"),
  defineText("Dedicated deployment"),
  defineText("Hands-on support"),
];

/** The security and admin features compared on every self-serve card. */
const SELF_SERVE_FEATURES: PlanFeature[] = [
  "sso",
  "scim",
  "audit_log",
  "audit_streaming",
];

const ENTERPRISE_MAILTO = `mailto:${LODGE_CONTACT_EMAIL}?subject=${encodeURIComponent(
  "Lodge Enterprise",
)}`;

/**
 * The paid plans side by side with the billing interval toggle. Each card has
 * at most one action: the current plan shows a badge and another plan or
 * interval a switch. On the Free plan every card offers an upgrade instead,
 * and on the Growth trial every card offers to choose that plan.
 */
export function TenantPlanOptions({
  options,
  current,
  trial = false,
  currentInterval,
  interval,
  onIntervalChange,
  changesEnabled,
  endingSoon,
  busy,
  onChoose,
  onUpgrade,
  compact = false,
}: {
  options: PaidPlanOption[];
  current: SelfServePlanKey;
  /** The organization is on the cardless Growth trial, with no subscription yet. */
  trial?: boolean;
  currentInterval: BillingInterval | null;
  interval: BillingInterval;
  onIntervalChange: (next: BillingInterval) => void;
  /** Whether this organization can change plans now; on Free or the trial, whether it can upgrade. */
  changesEnabled: boolean;
  /** A cancellation is scheduled: plan changes wait until it is withdrawn. */
  endingSoon: boolean;
  busy: boolean;
  onChoose: (action: PendingPlanAction) => void;
  onUpgrade: (plan: PlanKey, interval: BillingInterval) => void;
  /** Tighter cards for the in-place picker, so all three fit a laptop screen. */
  compact?: boolean;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const dollars = (value: number) => formatNumber(value, WHOLE_USD);
  const monthsFree = yearlyMonthsFree(options);
  const free = current === "free";
  /** No subscription yet: every paid plan starts through Stripe Checkout. */
  const checkout = free || trial;
  const canChange = changesEnabled && !endingSoon;
  const currentFee = options.find((o) => o.plan === current);
  const space = compact
    ? {
        card: "p-4",
        price: "mt-3 text-3xl",
        block: "mt-4",
        rule: "mt-4 border-t pt-3",
        list: "mt-2 space-y-1 text-[13px]",
      }
    : {
        card: "p-5",
        price: "mt-4 text-4xl",
        block: "mt-5",
        rule: "mt-5 border-t pt-4",
        list: "mt-3 space-y-2 text-sm",
      };
  const feeOf = (option: PaidPlanOption) =>
    interval === "year" ? option.yearly_usd : option.monthly_usd;

  /** Each allowance as a bold figure and what it counts, so cards scan in columns. */
  const allowances = (
    option: PaidPlanOption,
  ): { value: string; label: string }[] => [
    { value: formatNumber(option.max_users), label: i18nT("people") },
    option.max_projects === null
      ? { value: i18nT("Unlimited"), label: i18nT("projects") }
      : { value: formatNumber(option.max_projects), label: i18nT("projects") },
    ...(option.max_concurrent_jobs === null
      ? []
      : [
          {
            value: formatNumber(option.max_concurrent_jobs),
            label: i18nT("jobs at once"),
          },
        ]),
    {
      value: formatNumber(option.compute_hours),
      label: i18nT("compute hours a month"),
    },
    {
      value: i18nT("{value0} GB", { value0: formatNumber(option.files_gib) }),
      label: i18nT("of files"),
    },
    {
      value: i18nT("{value0} GB", {
        value0: formatNumber(option.database_gib),
      }),
      label: i18nT("of database"),
    },
  ];

  const action = (option: PaidPlanOption) => {
    if (checkout) {
      return canChange ? (
        <Button
          className="w-full"
          variant={trial && option.plan !== current ? "outline" : "default"}
          onClick={() => onUpgrade(option.plan, interval)}
          disabled={busy}
        >
          {trial
            ? i18nT("Choose {value0}", { value0: option.name })
            : i18nT("Upgrade to {value0}", { value0: option.name })}
        </Button>
      ) : (
        <div className="h-9" aria-hidden="true" />
      );
    }
    const isCurrent = option.plan === current;
    if (isCurrent && interval === currentInterval) {
      return endingSoon ? (
        <div className="h-9" aria-hidden="true" />
      ) : (
        <div className="flex h-9 items-center justify-center rounded-md bg-muted text-sm text-muted-foreground">
          {i18nT("Your plan")}
        </div>
      );
    }
    if (!canChange) return <div className="h-9" aria-hidden="true" />;
    const upgrade =
      !isCurrent && feeOf(option) > (currentFee ? feeOf(currentFee) : 0);
    return (
      <Button
        variant={upgrade ? "default" : "outline"}
        className="w-full"
        onClick={() =>
          onChoose({ kind: "switch", plan: option.plan, interval })
        }
        disabled={busy}
      >
        {isCurrent
          ? interval === "year"
            ? i18nT("Switch to yearly")
            : i18nT("Switch to monthly")
          : i18nT("Switch to {value0}", { value0: option.name })}
      </Button>
    );
  };

  const priceNote = (option: PaidPlanOption): string | null =>
    interval === "year"
      ? monthsFree !== null
        ? i18nT("Billed yearly, {value0} months free", {
            value0: formatNumber(monthsFree),
          })
        : i18nT("Billed yearly")
      : monthsFree !== null
        ? i18nT("or {value0} a year, {value1} months free", {
            value0: dollars(option.yearly_usd),
            value1: formatNumber(monthsFree),
          })
        : null;

  const intervalButton = (value: BillingInterval, label: string) => (
    <button
      type="button"
      aria-pressed={interval === value}
      onClick={() => onIntervalChange(value)}
      className={cn(
        "inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        interval === value
          ? "bg-background text-foreground shadow-sm"
          : "text-muted-foreground hover:text-foreground",
      )}
    >
      {label}
      {value === "year" && monthsFree !== null && (
        <Pill tone="good">
          {i18nT("{value0} months free", { value0: formatNumber(monthsFree) })}
        </Pill>
      )}
    </button>
  );

  return (
    <div
      className={compact ? "space-y-3" : "space-y-4"}
      data-testid="plan-options"
    >
      <div
        role="group"
        aria-label={i18nT("Billing interval")}
        className="inline-flex rounded-lg border border-border bg-muted p-0.5"
      >
        {intervalButton("month", i18nT("Monthly"))}
        {intervalButton("year", i18nT("Yearly"))}
      </div>
      {endingSoon && changesEnabled && (
        <p className="text-sm text-amber-700 dark:text-amber-400">
          {i18nT("Choose Keep my plan to change plans.")}
        </p>
      )}

      <div
        className={cn("grid md:grid-cols-3", compact ? "gap-3" : "gap-4")}
      >
        {options.map((option) => {
          const isCurrent = option.plan === current;
          const note = priceNote(option);
          return (
            <section
              key={option.plan}
              data-testid={`plan-option-${option.plan}`}
              aria-label={option.name}
              className={cn(
                "relative flex flex-col rounded-xl border bg-card shadow-sm",
                space.card,
                isCurrent ? "selection-glass" : "border-border",
              )}
            >
              <div className="flex h-6 items-center justify-between gap-2">
                <h3 className="text-sm font-semibold tracking-wide">
                  {option.name}
                </h3>
                {isCurrent && (
                  <span className="rounded-full bg-primary px-2.5 py-0.5 text-[11px] font-semibold text-primary-foreground">
                    {trial ? i18nT("On trial") : i18nT("Current plan")}
                  </span>
                )}
              </div>
              <div className={cn("flex items-baseline gap-1", space.price)}>
                <span className="font-semibold tracking-tight tabular-nums">
                  {dollars(feeOf(option))}
                </span>
                <span className="text-sm text-muted-foreground">
                  {interval === "year" ? i18nT("/ year") : i18nT("/ month")}
                </span>
              </div>
              <p className="mt-1 h-4 text-xs text-muted-foreground">{note}</p>
              <div className={space.block}>{action(option)}</div>

              <div className={cn("border-border", space.rule)}>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {i18nT("Included")}
                </p>
                <ul className={space.list}>
                  {allowances(option).map(({ value, label }) => (
                    <li key={label} className="flex items-baseline gap-1.5">
                      <span className="font-semibold tabular-nums text-foreground">
                        {value}
                      </span>
                      <span className="text-muted-foreground">{label}</span>
                    </li>
                  ))}
                </ul>
              </div>

              <div className={cn("border-border", space.rule)}>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {i18nT("Security and admin")}
                </p>
                <ul className={space.list}>
                  {SELF_SERVE_FEATURES.map((feature) => {
                    const included = option.features.includes(feature);
                    return (
                      <li key={feature} className="flex items-center gap-2">
                        <span
                          className={cn(
                            "flex h-4 w-4 shrink-0 items-center justify-center rounded-full",
                            included
                              ? "bg-emerald-500 text-white"
                              : "bg-muted text-muted-foreground",
                          )}
                          aria-hidden="true"
                        >
                          {included ? (
                            <IconCheck size={10} stroke={3} />
                          ) : (
                            <IconMinus size={10} stroke={3} />
                          )}
                        </span>
                        <span
                          className={
                            included
                              ? "text-foreground"
                              : "text-muted-foreground"
                          }
                        >
                          {localizeText(FEATURE_LABELS[feature])}
                        </span>
                        <span className="sr-only">
                          {included ? i18nT("Included") : i18nT("Not included")}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
            </section>
          );
        })}

        <section
          data-testid="plan-option-enterprise"
          aria-label={i18nT("Enterprise")}
          className={cn(
            "flex flex-col rounded-xl bg-foreground text-background shadow-sm",
            space.card,
          )}
        >
          <div className="flex h-6 items-center">
            <h3 className="text-sm font-semibold tracking-wide">
              {i18nT("Enterprise")}
            </h3>
          </div>
          <div className={cn("font-semibold tracking-tight", space.price)}>
            {i18nT("Custom")}
          </div>
          <p className="mt-1 h-4 text-xs opacity-70">
            {i18nT("Limits set by contract")}
          </p>
          <div className={space.block}>
            <Button variant="secondary" className="w-full" asChild>
              <a href={ENTERPRISE_MAILTO}>{i18nT("Talk to us")}</a>
            </Button>
          </div>
          <div className={cn("border-background/20", space.rule)}>
            <p className="text-[11px] font-semibold uppercase tracking-wider opacity-70">
              {i18nT("Everything in Growth, plus")}
            </p>
            <ul className={space.list}>
              {ENTERPRISE_LINES.map((line) => (
                <li
                  key={localizeText(line)}
                  className="flex items-center gap-2"
                >
                  <span
                    className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-background text-foreground"
                    aria-hidden="true"
                  >
                    <IconCheck size={10} stroke={3} />
                  </span>
                  {localizeText(line)}
                </li>
              ))}
            </ul>
          </div>
        </section>
      </div>

      <p className="text-xs text-muted-foreground">
        {trial
          ? changesEnabled
            ? i18nT(
                "Choosing a plan opens Stripe to pay. The plan starts as soon as the payment goes through, and the trial ends then.",
              )
            : i18nT(
                "Plans cannot be chosen here. Contact Lodge to keep Growth after the trial.",
              )
          : free
            ? changesEnabled
              ? i18nT(
                  "Upgrading opens Stripe to pay. The new plan starts as soon as the payment goes through.",
                )
              : i18nT(
                  "Upgrades are not available here. Contact Lodge to change the plan.",
                )
            : `${i18nT(
                "Switching applies at once and Stripe prorates the fee for the rest of the period.",
              )} ${i18nT("Switching never removes people or projects.")}`}
      </p>
    </div>
  );
}
