import { isFull, type LimitUsage } from "@/components/PlanLimitNotice";
import {
  defineText,
  localizeText,
  useI18n,
  type LocalizedText,
} from "@/lib/i18n";
import { cn } from "@/lib/utils";

/** The `limits` field of `GET /billing/self`. */
export interface PlanLimits {
  users: LimitUsage;
  projects: LimitUsage;
  concurrent_jobs: LimitUsage;
}

/** One monthly allowance shown as a meter, such as a Free plan's compute hours. */
export interface AllowanceMeter {
  key: string;
  label: string;
  /** Null when the month's usage could not be read. */
  used: number | null;
  limit: number;
  unit: string;
}

const LIMIT_ROWS: { key: keyof PlanLimits; label: LocalizedText }[] = [
  { key: "users", label: defineText("People") },
  { key: "projects", label: defineText("Projects") },
  { key: "concurrent_jobs", label: defineText("Jobs at once") },
];

/** One bar row. A plain function, not a component, so the rows stay part of
 *  the panel's own element tree. */
function meterRow({
  key,
  label,
  used,
  limit,
  value,
}: {
  key: string;
  label: string;
  used: number;
  /** Null when there is no limit to measure against. */
  limit: number | null;
  value: string;
}) {
  const full = isFull({ used, limit });
  const share =
    limit === null || limit === 0
      ? 0
      : Math.min(100, Math.round((used / limit) * 100));
  return (
    <li
      key={key}
      className="grid grid-cols-[7rem_minmax(0,1fr)_auto] items-center gap-3"
    >
      <span className="truncate">{label}</span>
      {limit === null ? (
        <span />
      ) : (
        <div
          role="progressbar"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={limit}
          aria-valuenow={used}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn(
              "h-full rounded-full",
              full ? "bg-amber-500" : "bg-primary",
            )}
            style={{ width: `${share}%` }}
          />
        </div>
      )}
      <span
        className={cn(
          "tabular-nums",
          full ? "font-medium text-amber-700 dark:text-amber-400" : "",
        )}
      >
        {value}
      </span>
    </li>
  );
}

/**
 * What a self-serve organization uses against its plan's limits, as bars,
 * and on the Free plan its monthly allowances too. A lower plan never
 * removes people or projects, so usage above a limit is shown as it is and
 * only blocks new additions.
 */
export function TenantPlanLimits({
  limits,
  allowances = [],
}: {
  limits: PlanLimits;
  allowances?: AllowanceMeter[];
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const amount = (value: number) =>
    formatNumber(value, { maximumFractionDigits: 2 });

  return (
    <div className="rounded border border-border p-3" data-testid="plan-limits">
      <h3 className="text-sm font-semibold">{i18nT("What you're using")}</h3>
      <ul className="mt-3 space-y-2.5 text-sm">
        {LIMIT_ROWS.map(({ key, label }) => {
          const { used, limit } = limits[key];
          return meterRow({
            key,
            label: localizeText(label),
            used,
            limit,
            value:
              limit === null
                ? i18nT("{value0}, no limit", { value0: formatNumber(used) })
                : i18nT("{value0} of {value1}", {
                    value0: formatNumber(used),
                    value1: formatNumber(limit),
                  }),
          });
        })}
        {allowances.map((allowance) =>
          meterRow({
            key: allowance.key,
            label: allowance.label,
            used: allowance.used ?? 0,
            limit: allowance.limit,
            value:
              allowance.used === null
                ? i18nT("{value0} {value1} included", {
                    value0: amount(allowance.limit),
                    value1: allowance.unit,
                  })
                : i18nT("{value0} of {value1} {value2}", {
                    value0: amount(allowance.used),
                    value1: amount(allowance.limit),
                    value2: allowance.unit,
                  }),
          }),
        )}
      </ul>
      <p className="mt-3 text-xs text-muted-foreground">
        {i18nT(
          "At a limit, new people and projects are refused and extra jobs wait for an open slot.",
        )}
        {allowances.length > 0
          ? ` ${i18nT(
              "Monthly allowances refill at the start of each month. Storage is a fixed cap. Upgrade for more.",
            )}`
          : null}
      </p>
    </div>
  );
}
