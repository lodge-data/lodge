import { IconAlertTriangle } from "@tabler/icons-react";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";

export type ActivityStatus =
  | "running"
  | "done"
  | "retrying"
  | "failed"
  | "attention";

const STATUS_STYLE: Record<
  Exclude<ActivityStatus, "done">,
  { label: LocalizedText; className: string }
> = {
  running: {
    label: defineText("Running"),
    className: "lodge-thinking-shimmer text-muted-foreground",
  },
  retrying: {
    label: defineText("Retrying"),
    className: "text-muted-foreground",
  },
  failed: {
    label: defineText("Failed"),
    className: "font-medium text-destructive",
  },
  attention: {
    label: defineText("Needs attention"),
    className: "font-medium text-amber-600 dark:text-amber-400",
  },
};

/**
 * Quiet inline status label for an activity row. Completed steps stay silent
 * (success is the default) so only live, failed, or attention states pull eye
 * focus.
 */
export function ActivityStatusPill({ status }: { status: ActivityStatus }) {
  const { t: i18nT } = useI18n();
  if (status === "done") return null;
  const { label, className } = STATUS_STYLE[status];
  return (
    <span className={`shrink-0 text-caption tabular-nums ${className}`}>
      {i18nT(label)}
    </span>
  );
}

/**
 * Compact red/amber count labels for a collapsed work summary: hard tool
 * failures in destructive red, soft "needs attention" results in amber.
 * Renders nothing when every step succeeded.
 */
export function ActivityWorkBadges({
  errorCount,
  attentionCount,
}: {
  errorCount: number;
  attentionCount: number;
}) {
  const { t: i18nT } = useI18n();
  if (errorCount <= 0 && attentionCount <= 0) return null;
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5">
      {errorCount > 0 ? (
        <span className="inline-flex items-center gap-1 text-caption font-medium text-destructive tabular-nums">
          <IconAlertTriangle className="h-3 w-3" aria-hidden />
          {i18nT("{count, plural, one {# failed} other {# failed}}", {
            count: errorCount,
          })}
        </span>
      ) : null}
      {attentionCount > 0 ? (
        <span className="text-caption font-medium text-amber-600 tabular-nums dark:text-amber-400">
          {i18nT(
            "{count, plural, one {# needs attention} other {# need attention}}",
            {
              count: attentionCount,
            },
          )}
        </span>
      ) : null}
    </span>
  );
}
