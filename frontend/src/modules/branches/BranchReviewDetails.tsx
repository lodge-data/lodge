import {
  IconAlertTriangle,
  IconCircleCheck,
  IconCircleX,
  IconDownload,
  IconLoader2,
  IconPlayerStop,
  IconX,
} from "@tabler/icons-react";
import { IconAction } from "@/components/ui/icon-action";
import { Pill } from "@/components/ui/pill";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { formatWritebackCellPreview } from "@/modules/tabular-ontology/sourceWriteback";
import type {
  ProjectBranchReview,
  ProjectBranchRun,
  ProjectBranchRunHealth,
} from "./api";
import { RUNNING } from "./pollBranchRun";
import { MergeFacts } from "./BranchChangeMerge";
import { BranchOverlapItems } from "./BranchOverlapItems";
import {
  readableChangeName,
  readableKind,
  visibleChangeFacts,
  type ShowSurvivor,
} from "./branchReviewText";
import { changeKindVisual } from "./branchVisuals";

function describeStall(health: ProjectBranchRunHealth | null): string | null {
  if (!health?.stalled) return null;
  const silent = health.seconds_since_progress;
  const minutes = silent === null ? null : Math.floor(silent / 60);
  const since =
    minutes === null
      ? "some time"
      : minutes < 1
        ? "under a minute"
        : `${minutes}m`;
  const done =
    health.work_units_total === null
      ? `${health.work_units_done} ${health.work_unit}s done`
      : `${health.work_units_done} of ${health.work_units_total} ${health.work_unit}s done`;
  const remaining = health.seconds_remaining;
  const deadline =
    remaining === null
      ? null
      : remaining <= 0
        ? "past its deadline"
        : `deadline in ${Math.floor(remaining / 60)}m`;
  const blocked = health.blocked_reason
    ? `blocked: ${health.blocked_reason}`
    : null;
  return [`no progress for ${since}`, done, deadline, blocked]
    .filter(Boolean)
    .join(" · ");
}

export function ChangeInspector({
  change,
  onClose,
  onShowSurvivor,
}: {
  change: ProjectBranchReview["changes"][number];
  onClose: () => void;
  onShowSurvivor?: ShowSurvivor;
}) {
  const { t: i18nT } = useI18n();
  const displayName = readableChangeName(
    change.resource_kind,
    change.display_name,
  );
  const facts = visibleChangeFacts(change.details);
  const previousFingerprint =
    change.committed_fingerprint ?? change.before_fingerprint;
  const KindIcon = changeKindVisual(change.resource_kind).Icon;
  return (
    <section
      className="max-h-56 shrink-0 overflow-y-auto border-t bg-background"
      aria-label={i18nT("Change details for {value0}", {
        value0: displayName,
      })}
    >
      <div className="sticky top-0 flex h-10 items-center gap-2 border-b bg-background px-3">
        <KindIcon
          size={16}
          className="shrink-0 text-muted-foreground"
          aria-hidden
        />
        <span className="truncate text-body font-medium">{displayName}</span>
        <Pill className="capitalize">{change.change_type}</Pill>
        <span className="ml-auto" />
        <IconAction
          size="compact"
          label={defineSourceText("Close change details")}
          onClick={onClose}
        >
          <IconX size={16} />
        </IconAction>
      </div>
      <dl className="grid grid-cols-1 gap-x-3 gap-y-1.5 px-3 py-2 text-label @min-[400px]:grid-cols-[9rem_minmax(0,1fr)]">
        {change.resource_kind ? (
          <>
            <dt className="text-muted-foreground">{i18nT("Kind")}</dt>
            <dd className="whitespace-pre-wrap break-words">
              {readableKind(change.resource_kind)}
            </dd>
          </>
        ) : null}
        <MergeFacts merge={change.merge} onShowSurvivor={onShowSurvivor} />
        {change.summary ? (
          <>
            <dt className="text-muted-foreground">{i18nT("Summary")}</dt>
            <dd className="whitespace-pre-wrap break-words">
              {change.summary}
            </dd>
          </>
        ) : null}
        {change.source_writebacks && change.source_writebacks.length > 0 ? (
          <>
            <dt className="text-muted-foreground">
              {i18nT("Source updates on merge")}
            </dt>
            <dd className="min-w-0 space-y-1">
              <ul
                className="space-y-1"
                data-testid="branch-change-source-writebacks"
              >
                {change.source_writebacks.map((wb) => {
                  const preview = formatWritebackCellPreview({
                    location: wb.location,
                    read_value: wb.read_value,
                    source_value: wb.source_value,
                    lodge_value: wb.lodge_value,
                    property: wb.property_name,
                  });
                  return (
                    <li key={wb.id} className="break-words text-foreground">
                      {wb.location_url ? (
                        <a
                          href={wb.location_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="underline decoration-border underline-offset-2 hover:decoration-foreground"
                        >
                          {preview} ↗
                        </a>
                      ) : (
                        preview
                      )}
                    </li>
                  );
                })}
              </ul>
            </dd>
          </>
        ) : null}
        {facts.map((fact) => (
          <div className="contents" key={fact.key}>
            <dt className="break-words text-muted-foreground">{fact.label}</dt>
            <dd className="min-w-0 break-words">{fact.value}</dd>
          </div>
        ))}
      </dl>
      {previousFingerprint || change.after_fingerprint ? (
        <details className="border-t px-3 py-2 text-caption">
          <summary className="cursor-pointer text-muted-foreground">
            {i18nT("Technical versions")}
          </summary>
          <dl className="grid grid-cols-1 gap-2 pt-2 @min-[400px]:grid-cols-[7rem_minmax(0,1fr)]">
            {previousFingerprint ? (
              <>
                <dt>{i18nT("Previous version")}</dt>
                <dd className="break-all font-mono">{previousFingerprint}</dd>
              </>
            ) : null}
            {change.after_fingerprint ? (
              <>
                <dt>{i18nT("Branch version")}</dt>
                <dd className="break-all font-mono">
                  {change.after_fingerprint}
                </dd>
              </>
            ) : null}
          </dl>
        </details>
      ) : null}
    </section>
  );
}

/** Icon, fill and icon colour for each way a branch run can stand. */
const RUN_TONES = {
  stalled: {
    Icon: IconAlertTriangle,
    bg: "bg-amber-500/12",
    fg: "text-amber-600",
  },
  running: {
    Icon: IconLoader2,
    bg: "bg-surface-active/60",
    fg: "animate-spin text-primary",
  },
  failed: { Icon: IconCircleX, bg: "bg-destructive/5", fg: "text-destructive" },
  done: {
    Icon: IconCircleCheck,
    bg: "bg-emerald-500/8",
    fg: "text-emerald-600 dark:text-emerald-400",
  },
} as const;

export function RunProgress({
  run,
  onCancel,
}: {
  run: ProjectBranchRun;
  onCancel?: () => void;
}) {
  const { t: i18nT } = useI18n();
  const total = typeof run.progress.total === "number" ? run.progress.total : 0;
  const completed =
    total > 0 && typeof run.progress.completed === "number"
      ? run.progress.completed
      : (run.health?.work_units_done ?? Number(run.progress.completed ?? 0));
  const percent =
    total > 0 ? Math.min(100, Math.round((completed / total) * 100)) : 0;
  const stall = describeStall(run.health);
  const resolutions =
    run.action === "rebase" && Array.isArray(run.report.resources)
      ? run.report.resources
      : null;
  const unresolved =
    resolutions?.filter((item) => !item?.rebased && !item?.unchanged).length ??
    0;
  const revertStage =
    run.action === "revert"
      ? {
          freezing_commit: i18nT("Verifying retained changes"),
          copying_commit: i18nT("Creating recovery commit"),
          recording_revert: i18nT("Recording exclusions"),
        }[run.stage]
      : run.action === "recover_leftovers" && RUNNING.has(run.status)
        ? i18nT("Recovering left-out changes")
        : undefined;
  const active = RUNNING.has(run.status);
  const tone = stall
    ? RUN_TONES.stalled
    : active
      ? RUN_TONES.running
      : run.status === "failed" || run.status === "cancelled"
        ? RUN_TONES.failed
        : RUN_TONES.done;
  return (
    <div
      className={`flex min-h-10 shrink-0 flex-wrap items-center gap-2 border-b px-3 text-label ${tone.bg}`}
    >
      <tone.Icon size={16} aria-hidden className={`shrink-0 ${tone.fg}`} />
      <span className="font-medium capitalize">
        {stall
          ? i18nT("Stalled")
          : (revertStage ?? run.stage.replaceAll("_", " "))}
      </span>
      {active ? (
        <div className="h-1.5 min-w-20 flex-1 overflow-hidden rounded-full bg-muted">
          <div
            className={`h-full rounded-full ${stall ? "bg-amber-600" : "bg-primary"}`}
            style={{ width: `${percent}%` }}
          />
        </div>
      ) : (
        <span className="flex-1" />
      )}
      {stall ? (
        <span className="break-words text-amber-700 dark:text-amber-500">
          {stall}
        </span>
      ) : null}
      <span className="tabular-nums text-muted-foreground">
        {total
          ? i18nT("{value0}/{value1}", { value0: completed, value1: total })
          : i18nT("{value0} processed · {value1}", {
              value0: completed,
              value1: run.status,
            })}
      </span>
      {run.cancel_requested && RUNNING.has(run.status) ? (
        <span>{i18nT("Cancellation requested")}</span>
      ) : null}
      {onCancel && active && !run.cancel_requested ? (
        <IconAction
          size="compact"
          tone="danger"
          label={defineSourceText("Cancel branch operation")}
          onClick={onCancel}
        >
          <IconPlayerStop size={16} />
        </IconAction>
      ) : null}
      {run.error ? (
        <span className="basis-full break-words text-destructive">
          {run.error}
        </span>
      ) : null}
      {run.withheld ? (
        <span>
          {i18nT("Details hidden: this branch changes records you cannot open")}
        </span>
      ) : null}
      {resolutions ? (
        <span role="status">
          {i18nT("{value0} checked · {value1} need review", {
            value0: resolutions.length,
            value1: unresolved,
          })}
        </span>
      ) : null}
      {run.action === "revert" || run.action === "rebase" ? (
        <IconAction
          size="compact"
          label={
            run.action === "rebase"
              ? i18nT("Download resolution audit (JSON)")
              : i18nT("Download exclusion audit (JSON)")
          }
          onClick={() => {
            const url = URL.createObjectURL(
              new Blob([JSON.stringify(run, null, 2)], {
                type: "application/json",
              }),
            );
            const link = document.createElement("a");
            link.href = url;
            link.download = `branch-${run.action}-${run.id}.json`;
            link.click();
            window.setTimeout(() => URL.revokeObjectURL(url), 1000);
          }}
        >
          <IconDownload size={16} />
        </IconAction>
      ) : null}
    </div>
  );
}

export function ReviewRangeSummary({
  review,
  offset,
}: {
  review: ProjectBranchReview;
  offset: number;
}) {
  const { t } = useI18n();
  const range = `${offset + (review.changes.length ? 1 : 0)}–${offset + review.changes.length}${review.total_changes === null ? "" : ` / ${review.total_changes}${review.total_is_lower_bound ? "+" : ""}`}`;
  const hidden = review.hidden_changes ?? 0;
  return (
    <span className="min-w-0 flex-1 truncate tabular-nums text-muted-foreground">
      {range}
      {hidden > 0 ? (
        <>
          {" · "}
          <Tooltip>
            <TooltipTrigger asChild>
              <span
                tabIndex={0}
                className="cursor-help underline decoration-dotted underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {t("{value0} hidden by access rules", { value0: hidden })}
              </span>
            </TooltipTrigger>
            <TooltipContent side="top" className="max-w-xs">
              {t(
                "Changes to records your project access rules do not let you open are hidden from this list.",
              )}
            </TooltipContent>
          </Tooltip>
        </>
      ) : null}
    </span>
  );
}

/** The review's informational checks, each marked passed, warning, or failed. */
export function ReviewChecks({
  checks,
  deferredNote,
  className,
}: {
  checks: ProjectBranchReview["checks"];
  deferredNote?: string | null;
  className?: string;
}) {
  const { t } = useI18n();
  return (
    <div
      className={cn(
        "max-h-40 shrink-0 overflow-y-auto border-t bg-surface-raised px-3 py-2 text-label",
        className,
      )}
    >
      <ul className="space-y-1">
        {checks.map((check) => {
          const failed = check.status === "failed";
          const warning =
            !failed && Boolean(check.informational && check.reconcilable);
          const StatusIcon = failed
            ? IconCircleX
            : warning
              ? IconAlertTriangle
              : IconCircleCheck;
          return (
            <li
              key={check.name}
              className={cn(
                "flex items-start gap-2",
                failed
                  ? "text-destructive"
                  : warning
                    ? "text-amber-700 dark:text-amber-400"
                    : "text-muted-foreground",
              )}
            >
              <StatusIcon
                size={16}
                className={cn(
                  "mt-px shrink-0",
                  !failed &&
                    !warning &&
                    "text-emerald-600 dark:text-emerald-400",
                )}
                aria-label={
                  failed ? t("Failed") : warning ? t("Warning") : t("Passed")
                }
              />
              <div className="min-w-0 flex-1 space-y-1.5">
                <span className="break-words">{check.detail}</span>
                {check.examples?.length ? (
                  <BranchOverlapItems examples={check.examples} />
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      {deferredNote ? (
        <p className="mt-1.5 border-t border-border/60 pt-1.5 text-caption text-muted-foreground">
          {deferredNote}
        </p>
      ) : null}
    </div>
  );
}
