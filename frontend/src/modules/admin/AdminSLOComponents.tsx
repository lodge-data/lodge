/* eslint-disable react-refresh/only-export-components */
import {
  IconAlertTriangle,
  IconCheck,
  IconCircleX,
  IconLoader2,
  IconQuestionMark,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatNumber, formatRelativeAge } from "@/lib/format";
import { cn } from "@/lib/utils";
import { AdminMetricTile } from "./adminUxControls";
import { isIdleSurface, surfaceGuidance } from "./AdminSLOGuidance";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

export type SloStatus = "healthy" | "stale" | "failing" | "running" | "unknown";
export type SurfaceStatus = "ok" | "degraded" | "breached" | "unknown";
export type ViewMode = "surfaces" | "tasks";
export type TaskFilter = "all" | SloStatus | "attention";

export interface SloTask {
  task_name: string;
  description: LocalizedText;
  cron: string;
  enabled: boolean;
  status: SloStatus;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  last_duration_ms: number | null;
  next_run_at: string | null;
  stale_threshold_at: string | null;
}

export interface SloSummary {
  total: number;
  healthy: number;
  stale: number;
  failing: number;
  running: number;
  unknown: number;
}

export interface OverviewResponse {
  summary: SloSummary;
  tasks: SloTask[];
}

export interface SurfaceSlo {
  surface: string;
  title: LocalizedText;
  objective: string;
  measured: string;
  status: SurfaceStatus;
  window: string;
  available: boolean;
  detail: string | null;
}

export interface SurfacesResponse {
  surfaces: SurfaceSlo[];
}

export interface SurfaceSummary {
  ok: number;
  degraded: number;
  breached: number;
  unknown: number;
  idle: number;
}

export function SurfacePanel({
  surfaces,
  loading,
}: {
  surfaces: SurfaceSlo[] | null;
  loading: boolean;
}) {
  if (!surfaces) {
    return (
      <EmptyState
        text={loading ? defineSourceText("Loading surface SLOs...") : defineSourceText("No surface SLOs reported.")}
      />
    );
  }
  return (
    <div className="grid grid-cols-1 gap-2 xl:grid-cols-2">
      {surfaces.map((surface) => (
        <SurfaceCard key={surface.surface} surface={surface} />
      ))}
    </div>
  );
}

function SurfaceCard({ surface }: { surface: SurfaceSlo }) {
  const { t: i18nT } = useI18n();
  const guidance = surfaceGuidance(surface);
  return (
    <div className="rounded border border-border bg-background p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-medium text-foreground">
            {i18nT(surface.title)}
          </div>
          <div className="mt-0.5 text-xs text-muted-foreground">
            {surface.objective}
          </div>
        </div>
        <SurfaceBadge surface={surface} />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
        <Fact label={defineSourceText("Measured")} value={surface.measured} mono />
        <Fact label={defineSourceText("Window")} value={surface.window} />
      </div>
      <div className="mt-2 rounded border border-border bg-muted/30 px-2 py-1.5">
        <div className="text-xs font-medium text-foreground">
          {i18nT(guidance.title)}
        </div>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {i18nT(guidance.detail)}
        </p>
      </div>
      <div className="mt-2 flex justify-end">
        <Button asChild size="xs" variant="outline">
          <a href={guidance.href}>{i18nT(guidance.actionLabel)}</a>
        </Button>
      </div>
      {surface.detail && surface.status === "breached" && (
        <details className="mt-2 text-caption text-muted-foreground">
          <summary className="cursor-pointer hover:text-foreground">
            {i18nT("Failure evidence")}
          </summary>
          <p className="mt-1">{surface.detail}</p>
        </details>
      )}
    </div>
  );
}

export function TaskPanel({
  tasks,
  total,
  loading,
}: {
  tasks: SloTask[];
  total: number;
  loading: boolean;
}) {
  if (tasks.length === 0) {
    return (
      <EmptyState
        text={
          loading
            ? defineSourceText("Loading scheduled work...")
            : total === 0
              ? defineSourceText("No scheduled work has reported yet.")
              : defineSourceText("No jobs match the current filters.")
        }
      />
    );
  }
  return (
    <div className="space-y-1">
      {tasks.map((task) => (
        <TaskRow key={task.task_name} task={task} />
      ))}
    </div>
  );
}

function TaskRow({ task }: { task: SloTask }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded border border-border bg-background px-2 py-2">
      <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-2">
        <StatusIcon status={task.status} />
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium text-foreground">
              {humanTaskName(task.task_name)}
            </span>
            <TaskBadge status={task.status} />
            {!task.enabled && (
              <span className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
                {i18nT("Disabled")}
              </span>
            )}
          </div>
          <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">
            {i18nT(task.description || task.task_name)}
          </p>
          {task.last_error && (
            <p className="mt-1 rounded border border-destructive/30 bg-destructive/10 px-2 py-1 text-xs text-destructive">
              {task.last_error}
            </p>
          )}
        </div>
        <div className="hidden text-right text-xs text-muted-foreground md:block">
          <div>
            {task.last_run_at
              ? formatRelativeAge(task.last_run_at)
              : i18nT("Never run")}
          </div>
          <div>{formatDuration(task.last_duration_ms)}</div>
        </div>
      </div>
      <details className="mt-2 text-xs text-muted-foreground">
        <summary className="cursor-pointer hover:text-foreground">
          {i18nT("Schedule details")}
        </summary>
        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <Fact label={defineSourceText("Schedule")} value={task.cron || defineSourceText("Not scheduled")} mono />
          <Fact label={defineSourceText("Last run")} value={formatDateTime(task.last_run_at)} />
          <Fact label={defineSourceText("Next run")} value={formatDateTime(task.next_run_at)} />
          <Fact
            label={defineSourceText("Stale after")}
            value={formatDateTime(task.stale_threshold_at)}
          />
        </div>
      </details>
    </div>
  );
}

export function SummaryTile({
  label,
  value,
}: {
  label: LocalizedText;
  value: number;
  tone: "good" | "warn" | "bad" | "neutral";
}) {
  const { t: i18nT } = useI18n();
  return <AdminMetricTile label={i18nT(label)} value={formatNumber(value)} />;
}

export function ModeButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      type="button"
      size="xs"
      variant={active ? "secondary" : "ghost"}
      onClick={onClick}
      className="h-7"
    >
      {children}
    </Button>
  );
}

function StatusIcon({ status }: { status: SloStatus }) {
  const common = "mt-0.5 h-4 w-4 shrink-0";
  if (status === "healthy")
    return <IconCheck className={`${common} text-emerald-600`} />;
  if (status === "failing")
    return <IconCircleX className={`${common} text-destructive`} />;
  if (status === "stale")
    return <IconAlertTriangle className={`${common} text-amber-600`} />;
  if (status === "running")
    return <IconLoader2 className={`${common} animate-spin text-blue-600`} />;
  return <IconQuestionMark className={`${common} text-muted-foreground`} />;
}

function SurfaceBadge({ surface }: { surface: SurfaceSlo }) {
  if (isIdleSurface(surface))
    return <Badge label={defineSourceText("No recent activity")} tone="neutral" />;
  if (!surface.available) return <Badge label={defineSourceText("Setup needed")} tone="warn" />;
  if (surface.status === "ok")
    return <Badge label={defineSourceText("Meeting target")} tone="good" />;
  if (surface.status === "degraded")
    return <Badge label={defineSourceText("Degraded")} tone="warn" />;
  if (surface.status === "breached")
    return <Badge label={defineSourceText("Breached")} tone="bad" />;
  return <Badge label={defineSourceText("Needs review")} tone="warn" />;
}

function TaskBadge({ status }: { status: SloStatus }) {
  if (status === "healthy") return <Badge label={defineSourceText("Healthy")} tone="good" />;
  if (status === "stale") return <Badge label={defineSourceText("Stale")} tone="warn" />;
  if (status === "failing") return <Badge label={defineSourceText("Failing")} tone="bad" />;
  if (status === "running") return <Badge label={defineSourceText("Running")} tone="info" />;
  return <Badge label={defineSourceText("Unknown")} tone="neutral" />;
}

function Badge({
  label,
  tone,
}: {
  label: LocalizedText;
  tone: "good" | "warn" | "bad" | "info" | "neutral";
}) {
  const { t: i18nT } = useI18n();
  const className =
    tone === "good"
      ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-300"
      : tone === "warn"
        ? "border-amber-300 bg-amber-50 text-amber-700 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-300"
        : tone === "bad"
          ? "border-destructive/30 bg-destructive/10 text-destructive"
          : tone === "info"
            ? "border-blue-200 bg-blue-50 text-blue-700 dark:border-blue-500/40 dark:bg-blue-500/10 dark:text-blue-300"
            : "border-border bg-muted text-muted-foreground";
  return (
    <span
      className={`rounded border px-1.5 py-0.5 text-caption font-medium ${className}`}
    >
      {i18nT(label)}
    </span>
  );
}

function Fact({
  label,
  value,
  mono,
}: {
  label: LocalizedText;
  value: string;
  mono?: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div>
      <div className="text-caption uppercase tracking-wide text-muted-foreground">
        {i18nT(label)}
      </div>
      <div
        className={cn(
          "mt-0.5 text-foreground",
          mono && "font-mono text-caption",
        )}
      >
        {value}
      </div>
    </div>
  );
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
      {text}
    </div>
  );
}

export function buildAnswer(
  summary: SloSummary | undefined,
  surfaces: SurfaceSummary,
) {
  const issueCount = jobIssues(summary) + surfaces.breached + surfaces.degraded;
  if (issueCount === 0) {
    return {
      title: defineText("Lodge is meeting its tracked service targets"),
      detail: defineText(
        "No surface breaches or scheduled-work failures are currently reported.",
      ),
      className:
        "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-200",
    };
  }
  if (surfaces.breached > 0 || (summary?.failing ?? 0) > 0) {
    return {
      title: defineText("Some service targets are breached"),
      detail: defineText(
        "Review breached surfaces and failing scheduled work first; these are the operator actions most likely to affect users.",
      ),
      className: "border-destructive/30 bg-destructive/10 text-destructive",
    };
  }
  return {
    title: defineText("Some targets need attention"),
    detail: defineText(
      "No hard breach is reported, but degraded surfaces, stale jobs, or unknown status should be reviewed.",
    ),
    className:
      "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-200",
  };
}

export function summarizeSurfaces(surfaces: SurfaceSlo[]): SurfaceSummary {
  return {
    ok: surfaces.filter((s) => s.available && s.status === "ok").length,
    degraded: surfaces.filter((s) => s.available && s.status === "degraded")
      .length,
    breached: surfaces.filter((s) => s.available && s.status === "breached")
      .length,
    unknown: surfaces.filter(
      (s) => !s.available || (s.status === "unknown" && !isIdleSurface(s)),
    ).length,
    idle: surfaces.filter(isIdleSurface).length,
  };
}

export function jobIssues(summary: SloSummary | undefined): number {
  if (!summary) return 0;
  return summary.failing + summary.stale;
}

export function unknownTotal(
  summary: SloSummary | undefined,
  surfaces: SurfaceSummary,
): number {
  return (summary?.unknown ?? 0) + surfaces.unknown;
}

export function needsAttention(status: SloStatus): boolean {
  return status === "failing" || status === "stale" || status === "unknown";
}

export function statusRank(status: SloStatus): number {
  if (status === "failing") return 0;
  if (status === "stale") return 1;
  if (status === "unknown") return 2;
  if (status === "running") return 3;
  return 4;
}

function formatDuration(ms: number | null): string {
  if (ms === null || ms === undefined) return "No duration";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60_000)}m ${Math.floor((ms % 60_000) / 1000)}s`;
}

function humanTaskName(name: string): string {
  return name
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
