import {
  IconClock,
  IconDeviceFloppy,
  IconPlayerPlay,
  IconPlayerStop,
  IconRefresh,
  IconSettings,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ScheduledTask } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { isActiveTaskStatus } from "./scheduledTaskStatus";

interface ListResponse {
  tasks: ScheduledTask[];
}

const TASK_COPY: Record<
  string,
  { name: LocalizedText; description: LocalizedText }
> =
  {
    backup_daily: {
      name: defineText("Database backup"),
      description: defineText(
        "Creates database snapshots used for restore and audit evidence.",
      ),
    },
    backup_verify_daily: {
      name: defineText("Backup verification"),
      description: defineText(
        "Checks recent backup files so corrupt snapshots are caught early.",
      ),
    },
    retention_purge_daily: {
      name: defineText("Retention cleanup"),
      description: defineText(
        "Deletes records that have passed their retention window.",
      ),
    },
    dr_alerts_dispatch: {
      name: defineText("Recovery alerts"),
      description: defineText(
        "Reviews recovery signals and sends alerts when evidence is missing.",
      ),
    },
    synthetic_probes_dispatch: {
      name: defineText("System probes"),
      description: defineText(
        "Checks database, object storage, realtime, and other dependencies.",
      ),
    },
    audit_chain_verify: {
      name: defineText("Audit log verification"),
      description: defineText(
        "Confirms the audit chain has not been tampered with or truncated.",
      ),
    },
    llm_models_sync_daily: {
      name: defineText("Model catalog sync"),
      description: defineText(
        "Lists each provider's models, merges pricing, adds new models and disables ones no longer offered.",
      ),
    },
    health_compute_6h: {
      name: defineText("Asset health compute"),
      description: defineText(
        "Refreshes asset health summaries used by admin diagnostics.",
      ),
    },
    quality_eval_3h: {
      name: defineText("Quality rule evaluation"),
      description: defineText(
        "Runs enabled data quality checks and records outcomes.",
      ),
    },
    transform_dispatch_5m: {
      name: defineText("Transform scheduler"),
      description: defineText(
        "Starts transforms that are due or have fresh upstream inputs.",
      ),
    },
    managed_pipeline_dispatch_1m: {
      name: defineText("Pipeline scheduler"),
      description: defineText(
        "Advances active managed pipeline runs and scheduled triggers.",
      ),
    },
    managed_pipeline_writebacks_1m: {
      name: defineText("Pipeline writebacks"),
      description: defineText(
        "Persists managed pipeline outputs and metadata updates.",
      ),
    },
    notifications_dispatch_2m: {
      name: defineText("Notifications"),
      description: defineText("Delivers queued user notifications."),
    },
    webhook_dispatch_2m: {
      name: defineText("Webhooks"),
      description: defineText("Delivers queued webhook events to subscribers."),
    },
    workspace_index_2m: {
      name: defineText("Workspace index"),
      description: defineText(
        "Keeps workspace search and navigation metadata fresh.",
      ),
    },
    search_index_2m: {
      name: defineText("Search index"),
      description: defineText("Keeps searchable content up to date."),
    },
    storage_metering_30m: {
      name: defineText("Storage metering"),
      description: defineText(
        "Measures storage use for operations and billing visibility.",
      ),
    },
    database_metering_30m: {
      name: defineText("Database metering"),
      description: defineText(
        "Measures PostgreSQL heap, index, and TOAST storage by tenant.",
      ),
    },
    active_users_metering_1h: {
      name: defineText("Active user metering"),
      description: defineText(
        "Measures active usage for operational reporting.",
      ),
    },
    saved_search_alerts_5m: {
      name: defineText("Saved search alerts"),
      description: defineText(
        "Checks saved searches and sends matching alerts.",
      ),
    },
    asset_graph_sensors_2m: {
      name: defineText("Asset graph sensors"),
      description: defineText("Turns recent app events into asset graph work."),
    },
  };

const CADENCE_OPTIONS = [
  { label: defineText("Every minute"), value: "*/1 * * * *" },
  { label: defineText("Every 2 minutes"), value: "*/2 * * * *" },
  { label: defineText("Every 5 minutes"), value: "*/5 * * * *" },
  { label: defineText("Every 15 minutes"), value: "*/15 * * * *" },
  { label: defineText("Hourly"), value: "0 * * * *" },
  { label: defineText("Every 3 hours"), value: "30 */3 * * *" },
  { label: defineText("Every 6 hours"), value: "0 */6 * * *" },
  { label: defineText("Daily at 3 AM"), value: "0 3 * * *" },
  { label: defineText("Daily at 4 AM"), value: "0 4 * * *" },
  { label: defineText("Daily at 5 AM"), value: "0 5 * * *" },
  { label: defineText("Weekly Sunday at 5 AM"), value: "0 5 * * 0" },
];

function formatDate(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}

function formatDuration(ms: number | null): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60_000)}m ${Math.floor((ms % 60_000) / 1000)}s`;
}

function formatBytes(bytes: number | null): string {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const kib = bytes / 1024;
  if (kib < 1024) return `${kib.toFixed(1)} KiB`;
  const mib = kib / 1024;
  if (mib < 1024) return `${mib.toFixed(1)} MiB`;
  return `${(mib / 1024).toFixed(2)} GiB`;
}

function taskCopy(task: ScheduledTask) {
  return (
    TASK_COPY[task.task_name] ?? {
      name: task.task_name.replaceAll("_", " "),
      description: task.description,
    }
  );
}

function formatCadence(cron: string): LocalizedText {
  return (
    CADENCE_OPTIONS.find((option) => option.value === cron)?.label ?? "Custom"
  );
}

function statusClass(status: string | null): string {
  if (status === "success") return "text-emerald-600 dark:text-emerald-400";
  if (status === "failure") return "text-destructive";
  if (status === "running" || status === "queued") {
    return "text-blue-600 dark:text-blue-400";
  }
  if (status === "cancelling") return "text-amber-600 dark:text-amber-400";
  return "text-muted-foreground";
}

function formatFailureMessage(task: ScheduledTask): string | null {
  const error = task.last_error;
  if (!error) return null;
  if (task.task_name === "backup_daily" && error.includes("/backups")) {
    return defineSourceText("Backup storage is not writable. Configure a writable backup location, then run the job again.");
  }
  if (
    task.task_name === "backup_verify_daily" &&
    error.toLowerCase().includes("pg_restore")
  ) {
    return defineSourceText("Backup verification failed while reading a snapshot. Check the backup file and restore tooling.");
  }
  if (error.toLowerCase().includes("not authenticated")) {
    return defineSourceText("The job could not authenticate to a required service.");
  }
  if (error.toLowerCase().includes("accessdenied")) {
    return defineSourceText("The job does not have permission to access a required resource.");
  }
  return defineSourceText("The job failed. Check server logs for the technical error.");
}

export function AdminScheduledTasks() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [tasks, setTasks] = useState<ScheduledTask[]>([]);
  const [loading, setLoading] = useState(false);
  const [runningTask, setRunningTask] = useState<string | null>(null);
  const [cancellingTask, setCancellingTask] = useState<string | null>(null);
  const [configuringTask, setConfiguringTask] = useState<string | null>(null);
  const [savingConfig, setSavingConfig] = useState<string | null>(null);
  const [draftCron, setDraftCron] = useState("");
  const [draftEnabled, setDraftEnabled] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ListResponse>("/admin/scheduled-tasks");
      setTasks(data.tasks);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load tasks"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!tasks.some((task) => isActiveTaskStatus(task.last_status))) return;
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [load, tasks]);

  const runNow = async (task: ScheduledTask) => {
    const copy = taskCopy(task);
    if (
      !(await confirm({
        title: defineText("Run {value0}?", { value0: i18nT(copy.name) }),
        description: i18nT(
          "This queues worker-backed work and reports progress here.",
        ),
        confirmLabel: i18nT("Queue run"),
        variant: "default",
      }))
    ) {
      return;
    }
    setRunningTask(task.task_name);
    setError(null);
    try {
      await apiFetch(
        `/admin/scheduled-tasks/${encodeURIComponent(task.task_name)}/run`,
        {
          method: "POST",
        },
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Task run failed"));
    } finally {
      setRunningTask(null);
    }
  };

  const cancelRun = async (task: ScheduledTask) => {
    const copy = taskCopy(task);
    if (
      !(await confirm({
        title: defineText("Cancel {value0}?", { value0: i18nT(copy.name) }),
        description: i18nT(
          "The worker will stop at the next safe checkpoint and preserve the latest progress message.",
        ),
        confirmLabel: i18nT("Cancel run"),
        variant: "destructive",
      }))
    ) {
      return;
    }
    setCancellingTask(task.task_name);
    setError(null);
    try {
      await apiFetch(
        `/admin/scheduled-tasks/${encodeURIComponent(task.task_name)}/cancel`,
        { method: "POST" },
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Task cancel failed"));
    } finally {
      setCancellingTask(null);
    }
  };

  const openConfig = (task: ScheduledTask) => {
    setConfiguringTask(task.task_name);
    setDraftCron(task.cron);
    setDraftEnabled(task.enabled);
  };

  const saveConfig = async (task: ScheduledTask) => {
    setSavingConfig(task.task_name);
    setError(null);
    try {
      await apiFetch(
        `/admin/scheduled-tasks/${encodeURIComponent(task.task_name)}/config`,
        {
          method: "PATCH",
          body: JSON.stringify({
            cron: draftCron === task.default_cron ? null : draftCron,
            enabled:
              draftEnabled === task.default_enabled ? null : draftEnabled,
          }),
        },
      );
      setConfiguringTask(null);
      await load();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Task configuration failed"),
      );
    } finally {
      setSavingConfig(null);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconClock className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Scheduled jobs")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="border-b border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
        {i18nT(
          "Worker-backed operational jobs. Adjust cadence, pause noisy work, run a job now, or cancel active work from this page.",
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {tasks.length === 0 ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {loading ? i18nT("Loading...") : i18nT("No registered jobs")}
          </div>
        ) : (
          <div className="overflow-hidden rounded border border-border">
            <table className="w-full text-xs">
              <thead className="bg-muted/30">
                <tr>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Job")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Cadence")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Last run")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Status")}
                  </th>
                  <th className="px-3 py-2 text-right font-semibold text-muted-foreground">
                    {i18nT("Duration")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Next run")}
                  </th>
                  <th className="w-40 px-3 py-2"></th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((task) => (
                  <ScheduledTaskRow
                    key={task.task_name}
                    task={task}
                    runningTask={runningTask}
                    cancellingTask={cancellingTask}
                    configuringTask={configuringTask}
                    savingConfig={savingConfig}
                    draftCron={draftCron}
                    draftEnabled={draftEnabled}
                    setDraftCron={setDraftCron}
                    setDraftEnabled={setDraftEnabled}
                    openConfig={openConfig}
                    closeConfig={() => setConfiguringTask(null)}
                    saveConfig={saveConfig}
                    runNow={runNow}
                    cancelRun={cancelRun}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function ScheduledTaskRow({
  task,
  runningTask,
  cancellingTask,
  configuringTask,
  savingConfig,
  draftCron,
  draftEnabled,
  setDraftCron,
  setDraftEnabled,
  openConfig,
  closeConfig,
  saveConfig,
  runNow,
  cancelRun,
}: {
  task: ScheduledTask;
  runningTask: string | null;
  cancellingTask: string | null;
  configuringTask: string | null;
  savingConfig: string | null;
  draftCron: string;
  draftEnabled: boolean;
  setDraftCron: (value: string) => void;
  setDraftEnabled: (value: boolean) => void;
  openConfig: (task: ScheduledTask) => void;
  closeConfig: () => void;
  saveConfig: (task: ScheduledTask) => void;
  runNow: (task: ScheduledTask) => void;
  cancelRun: (task: ScheduledTask) => void;
}) {
  const { t: i18nT } = useI18n();
  const copy = taskCopy(task);
  const isConfiguring = configuringTask === task.task_name;
  const failureMessage = formatFailureMessage(task);
  const cadencePreset = CADENCE_OPTIONS.some(
    (option) => option.value === draftCron,
  )
    ? draftCron
    : "custom";

  return (
    <>
      <tr className="border-t border-border align-top hover:bg-surface-hover">
        <td className="px-3 py-2">
          <div className="font-medium text-foreground">
            {i18nT(copy.name)}
          </div>
          <div className="max-w-md text-caption text-muted-foreground">
            {i18nT(copy.description)}
          </div>
          {!task.enabled && (
            <div className="text-caption uppercase text-amber-600 dark:text-amber-400">
              {i18nT("Paused")}
            </div>
          )}
        </td>
        <td className="px-3 py-2 text-muted-foreground">
          <div>
            {task.enabled ? i18nT(formatCadence(task.cron)) : i18nT("Paused")}
          </div>
          {(task.cron_override || task.enabled_override !== null) && (
            <div className="text-caption text-blue-600 dark:text-blue-400">
              {i18nT("Custom")}
            </div>
          )}
        </td>
        <td className="px-3 py-2 text-muted-foreground">
          {formatDate(task.last_run_at)}
        </td>
        <td className={`px-3 py-2 ${statusClass(task.last_status)}`}>
          {task.last_status ?? "—"}
          {(task.progress_message || task.progress_phase) && (
            <TaskProgress task={task} />
          )}
          {failureMessage && (
            <div className="max-w-80 text-wrap text-caption text-destructive">
              {failureMessage}
            </div>
          )}
        </td>
        <td className="px-3 py-2 text-right font-mono text-muted-foreground">
          {formatDuration(task.last_duration_ms)}
        </td>
        <td className="px-3 py-2 text-muted-foreground">
          {formatDate(task.next_run_at)}
        </td>
        <td className="px-3 py-2">
          <div className="flex items-center justify-end gap-1">
            {isActiveTaskStatus(task.last_status) ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => cancelRun(task)}
                disabled={
                  cancellingTask === task.task_name ||
                  task.last_status === "cancelling"
                }
              >
                <IconPlayerStop className="mr-1 h-3.5 w-3.5" />
                {cancellingTask === task.task_name ||
                task.last_status === "cancelling"
                  ? i18nT("Cancelling...")
                  : i18nT("Cancel")}
              </Button>
            ) : (
              <Button
                size="sm"
                variant="outline"
                onClick={() => runNow(task)}
                disabled={runningTask === task.task_name || !task.enabled}
              >
                <IconPlayerPlay className="mr-1 h-3.5 w-3.5" />
                {runningTask === task.task_name
                  ? i18nT("Queuing...")
                  : i18nT("Run now")}
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => (isConfiguring ? closeConfig() : openConfig(task))}
            >
              {isConfiguring ? (
                <IconX className="h-3.5 w-3.5" />
              ) : (
                <IconSettings className="h-3.5 w-3.5" />
              )}
            </Button>
          </div>
        </td>
      </tr>
      {isConfiguring && (
        <tr className="border-t border-border bg-muted/15">
          <td colSpan={7} className="px-3 py-3">
            <div className="grid gap-3 md:grid-cols-[minmax(160px,220px)_1fr_auto] md:items-end">
              <label className="space-y-1">
                <span className="text-caption font-medium text-muted-foreground">
                  {i18nT("State")}
                </span>
                <select
                  value={draftEnabled ? "enabled" : "paused"}
                  onChange={(event) =>
                    setDraftEnabled(event.target.value === "enabled")
                  }
                  className="h-8 w-full rounded border border-border bg-background px-2 text-xs"
                >
                  <option value="enabled">{i18nT("Enabled")}</option>
                  <option value="paused">{i18nT("Paused")}</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-caption font-medium text-muted-foreground">
                  {i18nT("Cadence")}
                </span>
                <div className="grid gap-2 md:grid-cols-[minmax(180px,260px)_1fr]">
                  <select
                    value={cadencePreset}
                    onChange={(event) => {
                      if (event.target.value !== "custom") {
                        setDraftCron(event.target.value);
                      }
                    }}
                    className="h-8 rounded border border-border bg-background px-2 text-xs"
                  >
                    {CADENCE_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {i18nT(option.label)}
                      </option>
                    ))}
                    <option value="custom">{i18nT("Custom")}</option>
                  </select>
                  <input
                    value={draftCron}
                    onChange={(event) => setDraftCron(event.target.value)}
                    className="h-8 rounded border border-border bg-background px-2 font-mono text-xs"
                    placeholder={i18nT("Custom cron")}
                  />
                </div>
              </label>
              <div className="flex justify-end gap-2">
                <Button size="sm" variant="outline" onClick={closeConfig}>
                  {i18nT("Cancel")}
                </Button>
                <Button
                  size="sm"
                  onClick={() => saveConfig(task)}
                  disabled={savingConfig === task.task_name}
                >
                  <IconDeviceFloppy className="mr-1 h-3.5 w-3.5" />
                  {savingConfig === task.task_name
                    ? i18nT("Saving...")
                    : i18nT("Save")}
                </Button>
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function TaskProgress({ task }: { task: ScheduledTask }) {
  const { rich: i18nRich } = useI18n();
  const hasProgress =
    task.progress_current !== null &&
    task.progress_total !== null &&
    task.progress_total > 0;
  const percent = hasProgress
    ? Math.min(
        100,
        Math.round((task.progress_current! / task.progress_total!) * 100),
      )
    : null;
  return (
    <div className="mt-1 space-y-1 text-caption text-muted-foreground">
      <div className="max-w-80 text-wrap">
        {task.progress_message ?? task.progress_phase}
      </div>
      {hasProgress && (
        <div className="max-w-72">
          <div className="mb-0.5 flex items-center justify-between gap-2 font-mono">
            <span>
              {formatBytes(task.progress_current)} /{" "}
              {formatBytes(task.progress_total)}
            </span>
            <span>{percent}%</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded bg-muted">
            <div
              className="h-full rounded bg-blue-500"
              style={{ width: `${percent}%` }}
            />
          </div>
        </div>
      )}
      {task.progress_updated_at && (
        <div>
          {i18nRich("Updated {value0}", {
            value0: formatDate(task.progress_updated_at),
          })}
        </div>
      )}
    </div>
  );
}
