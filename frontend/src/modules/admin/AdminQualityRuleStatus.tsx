import {
  IconAlertTriangle,
  IconCheck,
  IconCircleDashed,
  IconX,
} from "@tabler/icons-react";
import type { ReactNode } from "react";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatDateTime, formatRelativeAge } from "@/lib/format";
import { AdminMetricTile } from "./adminUxControls";
import type { QualityRule } from "./AdminQualityRules";
import { useI18n } from "@/lib/i18n";

export function SummaryTile({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone: "good" | "bad" | "warn" | "neutral";
}) {
  return <AdminMetricTile label={label} value={value} tone={tone} />;
}

export function LatestResult({ rule }: { rule: QualityRule }) {
  const { t: i18nT } = useI18n();
  const outcome = rule.latest_outcome ?? "not_run";
  const config =
    outcome === "pass"
      ? {
          icon: <IconCheck className="h-3.5 w-3.5" />,
          label: i18nT("Passing"),
          className:
            "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-300",
        }
      : outcome === "fail"
        ? {
            icon: <IconX className="h-3.5 w-3.5" />,
            label: i18nT("Failing"),
            className:
              "border-destructive/30 bg-destructive/10 text-destructive",
          }
        : outcome === "error"
          ? {
              icon: <IconAlertTriangle className="h-3.5 w-3.5" />,
              label: i18nT("Error"),
              className:
                "border-amber-300 bg-amber-50 text-amber-700 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-300",
            }
          : {
              icon: <IconCircleDashed className="h-3.5 w-3.5" />,
              label: i18nT("Not run"),
              className: "border-border bg-muted text-muted-foreground",
            };
  return (
    <div className="space-y-0.5">
      <span
        className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-medium ${config.className}`}
      >
        {config.icon}
        {config.label}
      </span>
      {rule.latest_ran_at && (
        <div
          className="text-caption text-muted-foreground"
          title={formatDateTime(rule.latest_ran_at)}
        >
          {formatRelativeAge(rule.latest_ran_at)}
        </div>
      )}
      {rule.latest_message && (
        <div className="max-w-[18rem] truncate text-caption text-muted-foreground">
          {rule.latest_message}
        </div>
      )}
    </div>
  );
}

export function IconAction({
  label,
  onClick,
  children,
  disabled,
  danger,
  testId,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
  disabled?: boolean;
  danger?: boolean;
  testId?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={onClick}
          disabled={disabled}
          aria-label={label}
          data-testid={testId}
          className={`flex h-7 w-7 items-center justify-center rounded border border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground disabled:opacity-50 ${
            danger ? "hover:text-destructive" : ""
          }`}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="bottom">{label}</TooltipContent>
    </Tooltip>
  );
}
