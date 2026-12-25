import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";
import {
  HEALTH_DETAIL,
  HEALTH_PRESENTATION,
  rejectionReason,
  rejectionsByCount,
  type HealthTone,
  type IntakeHealth,
} from "./api";

const TONE_CLASS: Record<HealthTone, string> = {
  good: "border-emerald-600/30 bg-emerald-600/10 text-emerald-700 dark:text-emerald-300",
  neutral: "border-border bg-muted text-muted-foreground",
  warn: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  bad: "border-destructive/40 bg-destructive/10 text-destructive",
};

export function IntakeHealthBadge({ health }: { health: IntakeHealth }) {
  const { t: i18nT } = useI18n();
  const presentation = HEALTH_PRESENTATION[health.status];
  return (
    <span
      className={cn(
        "inline-flex w-fit items-center rounded border px-1.5 py-0.5 text-caption font-medium whitespace-nowrap",
        TONE_CLASS[presentation.tone],
      )}
    >
      {i18nT(presentation.label)}
    </span>
  );
}

/** The plain-language reason for the health verdict. When storing fails the
 *  backend's recorded error is the useful part, so it is shown verbatim. */
export function IntakeHealthDetail({ health }: { health: IntakeHealth }) {
  const { t: i18nT } = useI18n();
  const verbatim =
    (health.status === "failing" || health.status === "throttled") &&
    health.last_error;
  return (
    <span className="break-words">
      {i18nT(HEALTH_DETAIL[health.status])}
      {verbatim ? (
        <span className="block font-mono text-caption">{health.last_error}</span>
      ) : null}
    </span>
  );
}

export function LastMessageAge({ health }: { health: IntakeHealth }) {
  const { t: i18nT, formatRelativeTime, formatDateTime } = useI18n();
  if (!health.last_message_at) return <span>{i18nT("No messages yet")}</span>;
  return (
    <time
      dateTime={health.last_message_at}
      title={formatDateTime(health.last_message_at)}
    >
      {formatRelativeTime(health.last_message_at)}
    </time>
  );
}

/** Received / stored / duplicate / skipped / rejected, compact. */
export function IntakeCounters({
  health,
  className,
}: {
  health: IntakeHealth;
  className?: string;
}) {
  const { t: i18nT, formatCompactNumber, formatNumber } = useI18n();
  const items: [string, number][] = [
    [i18nT("received"), health.messages_received],
    [i18nT("stored"), health.messages_accepted],
    [i18nT("duplicate"), health.messages_duplicate],
    [i18nT("skipped"), health.messages_ignored],
    [i18nT("rejected"), health.messages_rejected],
  ];
  return (
    <dl
      className={cn(
        "flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground",
        className,
      )}
    >
      {items.map(([label, value]) => (
        <div key={label} className="flex items-baseline gap-1">
          <dd
            className="font-medium tabular-nums text-foreground"
            title={formatNumber(value)}
          >
            {formatCompactNumber(value)}
          </dd>
          <dt>{label}</dt>
        </div>
      ))}
    </dl>
  );
}

/** Skipped and rejected messages by reason since the source was created.
 *  Every reason is listed; nothing is cut off. */
export function RejectionReasonList({
  counts,
  className,
}: {
  counts: Record<string, number>;
  className?: string;
}) {
  const { t: i18nT, formatCompactNumber, formatNumber } = useI18n();
  const reasons = rejectionsByCount(counts);
  if (reasons.length === 0) return null;
  return (
    <ul className={cn("space-y-0.5 text-xs", className)}>
      {reasons.map(([code, count]) => (
        <li key={code} className="flex min-w-0 items-baseline gap-2">
          <span
            className="w-12 shrink-0 text-right tabular-nums font-medium"
            title={formatNumber(count)}
          >
            {formatCompactNumber(count)}
          </span>
          <span className="min-w-0 break-words" title={code}>
            {i18nT(rejectionReason(code))}
          </span>
        </li>
      ))}
    </ul>
  );
}
