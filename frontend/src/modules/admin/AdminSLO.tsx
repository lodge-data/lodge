import { IconGauge, IconRefresh, IconSearch } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import { AdminPageHeader } from "./adminUxControls";
import {
  buildAnswer,
  type OverviewResponse,
  jobIssues,
  ModeButton,
  needsAttention,
  type SloTask,
  type SurfacesResponse,
  SurfacePanel,
  type SurfaceSlo,
  summarizeSurfaces,
  SummaryTile,
  TaskPanel,
  type TaskFilter,
  unknownTotal,
  type ViewMode,
  statusRank,
} from "./AdminSLOComponents";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AdminSLO() {
  const { t: i18nT } = useI18n();
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [surfaces, setSurfaces] = useState<SurfaceSlo[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<ViewMode>("surfaces");
  const [taskFilter, setTaskFilter] = useState<TaskFilter>("attention");
  const [query, setQuery] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    const results = await Promise.allSettled([
      apiFetch<OverviewResponse>("/admin/slo/overview"),
      apiFetch<SurfacesResponse>("/admin/slo/dashboards"),
    ]);
    const errors: string[] = [];
    if (results[0].status === "fulfilled") setOverview(results[0].value);
    else errors.push(`Scheduled tasks: ${errorMessage(results[0].reason)}`);
    if (results[1].status === "fulfilled")
      setSurfaces(results[1].value.surfaces);
    else errors.push(`Surface SLOs: ${errorMessage(results[1].reason)}`);
    if (errors.length) setError(errors.join(" · "));
    setLoading(false);
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const surfaceSummary = useMemo(
    () => summarizeSurfaces(surfaces ?? []),
    [surfaces],
  );
  const answer = buildAnswer(overview?.summary, surfaceSummary);
  const tasks = useMemo(() => overview?.tasks ?? [], [overview?.tasks]);
  const visibleTasks = useMemo(
    () => filterTasks(tasks, taskFilter, query, i18nT),
    [i18nT, query, taskFilter, tasks],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="px-3 pb-2 pt-2">
        <AdminPageHeader
          icon={<IconGauge />}
          title={i18nT("SLO Overview")}
          description={defineSourceText("Service promises across user-facing surfaces and background work.")}
          actions={
            <CompactIconButton
              label={defineSourceText("Refresh SLO status")}
              onClick={load}
              disabled={loading}
            >
              <IconRefresh
                className={cn("h-4 w-4", loading && "animate-spin")}
              />
            </CompactIconButton>
          }
        />
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="space-y-3 overflow-y-auto p-3">
        <section className={cn("rounded border px-3 py-3", answer.className)}>
          <div className="text-caption font-medium opacity-75">
            {i18nT("Service answer")}
          </div>
          <div className="mt-1 text-lg font-semibold">
            {i18nT(answer.title)}
          </div>
          <p className="mt-1 text-sm opacity-85">{i18nT(answer.detail)}</p>
        </section>

        <div className="grid grid-cols-2 gap-2 lg:grid-cols-7">
          <SummaryTile
            label={defineSourceText("Active OK")}
            value={surfaceSummary.ok}
            tone="good"
          />
          <SummaryTile
            label={defineSourceText("Degraded")}
            value={surfaceSummary.degraded}
            tone="warn"
          />
          <SummaryTile
            label={defineSourceText("Breached")}
            value={surfaceSummary.breached}
            tone="bad"
          />
          <SummaryTile
            label={defineSourceText("Idle surfaces")}
            value={surfaceSummary.idle}
            tone="neutral"
          />
          <SummaryTile
            label={defineSourceText("Healthy jobs")}
            value={overview?.summary.healthy ?? 0}
            tone="good"
          />
          <SummaryTile
            label={defineSourceText("Job issues")}
            value={jobIssues(overview?.summary)}
            tone="bad"
          />
          <SummaryTile
            label={defineSourceText("Unknown")}
            value={unknownTotal(overview?.summary, surfaceSummary)}
            tone="neutral"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex rounded border border-border bg-background p-0.5">
            <ModeButton
              active={mode === "surfaces"}
              onClick={() => setMode("surfaces")}
            >
              {i18nT("Surfaces")}
            </ModeButton>
            <ModeButton
              active={mode === "tasks"}
              onClick={() => setMode("tasks")}
            >
              {i18nT("Scheduled work")}
            </ModeButton>
          </div>
          {mode === "tasks" && (
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <IconSearch className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={i18nT("Search jobs...")}
                  className="h-8 w-56 rounded border border-border bg-background pl-7 pr-2 text-xs"
                />
              </div>
              <select
                value={taskFilter}
                onChange={(event) =>
                  setTaskFilter(event.target.value as TaskFilter)
                }
                className="h-8 rounded border border-border bg-background px-2 text-xs"
              >
                <option value="attention">{i18nT("Needs attention")}</option>
                <option value="all">{i18nT("All jobs")}</option>
                <option value="failing">{i18nT("Failing")}</option>
                <option value="stale">{i18nT("Stale")}</option>
                <option value="running">{i18nT("Running")}</option>
                <option value="healthy">{i18nT("Healthy")}</option>
                <option value="unknown">{i18nT("Unknown")}</option>
              </select>
            </div>
          )}
        </div>

        {mode === "surfaces" ? (
          <SurfacePanel surfaces={surfaces} loading={loading} />
        ) : (
          <TaskPanel
            tasks={visibleTasks}
            total={tasks.length}
            loading={loading}
          />
        )}
      </div>
    </div>
  );
}

function filterTasks(
  tasks: SloTask[],
  taskFilter: TaskFilter,
  query: string,
  translate: ReturnType<typeof useI18n>["t"],
): SloTask[] {
  const needle = query.trim().toLowerCase();
  return tasks
    .filter((task) => {
      if (taskFilter === "attention" && !needsAttention(task.status))
        return false;
      if (
        taskFilter !== "all" &&
        taskFilter !== "attention" &&
        task.status !== taskFilter
      ) {
        return false;
      }
      if (!needle) return true;
      return [task.task_name, translate(task.description), task.last_error]
        .filter(Boolean)
        .some((value) => value!.toLowerCase().includes(needle));
    })
    .sort((a, b) => statusRank(a.status) - statusRank(b.status));
}

function errorMessage(value: unknown): string {
  return value instanceof Error ? value.message : String(value);
}
