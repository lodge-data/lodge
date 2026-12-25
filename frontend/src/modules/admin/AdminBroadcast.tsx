import {
  IconAlertTriangle,
  IconBell,
  IconEdit,
  IconInfoCircle,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { apiFetch } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface BroadcastMessage {
  id: string;
  created_at: string;
  message: string;
  severity: "info" | "warning" | "critical";
  starts_at: string | null;
  ends_at: string | null;
  dismissible: boolean;
  target_audience: "all" | "authenticated" | "admins";
  project_id: string | null;
  project_name: string | null;
  created_by: string | null;
}

interface ProjectOption {
  id: string;
  name: string;
}

type FormState = {
  message: string;
  severity: "info" | "warning" | "critical";
  starts_at: string;
  ends_at: string;
  dismissible: boolean;
  target_audience: "all" | "authenticated" | "admins";
  project_id: string;
};

type BroadcastStatus = "active" | "scheduled" | "expired";
type StatusFilter = "all" | BroadcastStatus;
type SeverityFilter = "all" | BroadcastMessage["severity"];
type AudienceFilter = "all" | BroadcastMessage["target_audience"];
type ProjectFilter = "all" | "global" | string;

const emptyForm: FormState = {
  message: "",
  severity: "info",
  starts_at: "",
  ends_at: "",
  dismissible: true,
  target_audience: "all",
  project_id: "",
};

function formatDate(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}

function severityClass(severity: string): string {
  if (severity === "critical") return "text-destructive";
  if (severity === "warning") return "text-amber-600 dark:text-amber-400";
  return "text-blue-600 dark:text-blue-400";
}

function severityLabel(severity: BroadcastMessage["severity"]): string {
  if (severity === "critical") return defineSourceText("Critical");
  if (severity === "warning") return defineSourceText("Warning");
  return defineSourceText("Info");
}

function audienceLabel(audience: BroadcastMessage["target_audience"]): string {
  if (audience === "admins") return defineSourceText("Admins");
  if (audience === "authenticated") return defineSourceText("Logged-in users");
  return defineSourceText("Everyone");
}

function broadcastStatus(
  msg: BroadcastMessage,
  now = new Date(),
): BroadcastStatus {
  const startsAt = msg.starts_at ? new Date(msg.starts_at) : null;
  const endsAt = msg.ends_at ? new Date(msg.ends_at) : null;
  if (startsAt && startsAt > now) return "scheduled";
  if (endsAt && endsAt <= now) return "expired";
  return "active";
}

function statusLabel(status: BroadcastStatus): string {
  if (status === "scheduled") return defineSourceText("Scheduled");
  if (status === "expired") return defineSourceText("Expired");
  return defineSourceText("Live");
}

function statusClass(status: BroadcastStatus): string {
  if (status === "active") {
    return "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300";
  }
  if (status === "scheduled") {
    return "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300";
  }
  return "border-border bg-muted text-muted-foreground";
}

function severityIcon(severity: BroadcastMessage["severity"]) {
  if (severity === "critical") return <IconAlertTriangle className="h-4 w-4" />;
  if (severity === "warning") return <IconAlertTriangle className="h-4 w-4" />;
  return <IconInfoCircle className="h-4 w-4" />;
}

function toIsoOrNull(local: string): string | null {
  if (!local) return null;
  try {
    return new Date(local).toISOString();
  } catch {
    return null;
  }
}

function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    // datetime-local expects YYYY-MM-DDTHH:mm in local time
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return "";
  }
}

export function AdminBroadcast() {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [messages, setMessages] = useState<BroadcastMessage[]>([]);
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("all");
  const [audienceFilter, setAudienceFilter] = useState<AudienceFilter>("all");
  const [projectFilter, setProjectFilter] = useState<ProjectFilter>("all");
  const [currentTime, setCurrentTime] = useState(() => new Date());

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [data, projectData] = await Promise.all([
        apiFetch<BroadcastMessage[]>("/admin/broadcast"),
        apiFetch<ProjectOption[]>("/admin/projects"),
      ]);
      setMessages(data);
      setProjects(
        [...projectData].sort((a, b) => a.name.localeCompare(b.name)),
      );
      setCurrentTime(new Date());
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const startCreate = () => {
    setForm(emptyForm);
    setEditing("new");
  };

  const startEdit = (msg: BroadcastMessage) => {
    setForm({
      message: msg.message,
      severity: msg.severity,
      starts_at: toLocalInput(msg.starts_at),
      ends_at: toLocalInput(msg.ends_at),
      dismissible: msg.dismissible,
      target_audience: msg.target_audience,
      project_id: msg.project_id ?? "",
    });
    setEditing(msg.id);
  };

  const cancel = () => {
    setEditing(null);
    setForm(emptyForm);
  };

  const save = async () => {
    if (!form.message.trim()) {
      setError(defineSourceText("Message cannot be empty"));
      return;
    }
    setError(null);
    const payload = {
      message: form.message,
      severity: form.severity,
      starts_at: toIsoOrNull(form.starts_at),
      ends_at: toIsoOrNull(form.ends_at),
      dismissible: form.dismissible,
      target_audience: form.target_audience,
      project_id: form.project_id || null,
    };
    try {
      if (editing === "new") {
        await apiFetch("/admin/broadcast", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      } else if (editing) {
        await apiFetch(`/admin/broadcast/${editing}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      }
      setEditing(null);
      setForm(emptyForm);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Save failed"));
    }
  };

  const remove = async (msg: BroadcastMessage) => {
    if (
      !(await confirm({
        title: i18nT("Delete broadcast message?"),
        description: i18nT("Users will stop seeing it immediately."),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/broadcast/${msg.id}`, { method: "DELETE" });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Delete failed"));
    }
  };

  const counts = useMemo(() => {
    return messages.reduce(
      (acc, message) => {
        acc[broadcastStatus(message, currentTime)] += 1;
        return acc;
      },
      { active: 0, scheduled: 0, expired: 0 },
    );
  }, [currentTime, messages]);
  const filteredMessages = useMemo(() => {
    return messages.filter((message) => {
      const status = broadcastStatus(message, currentTime);
      return (
        (statusFilter === "all" || status === statusFilter) &&
        (severityFilter === "all" || message.severity === severityFilter) &&
        (audienceFilter === "all" ||
          message.target_audience === audienceFilter) &&
        (projectFilter === "all" ||
          (projectFilter === "global"
            ? message.project_id === null
            : message.project_id === projectFilter))
      );
    });
  }, [
    audienceFilter,
    currentTime,
    messages,
    projectFilter,
    severityFilter,
    statusFilter,
  ]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconBell className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Broadcast Messages")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={startCreate}>
            <IconPlus className="mr-1 h-3.5 w-3.5" />
            {i18nT("New broadcast")}
          </Button>
          <button
            onClick={load}
            disabled={loading}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
            {i18nT("Refresh")}
          </button>
        </div>
      </div>
      <Separator />

      <div className="grid gap-3 border-b border-border bg-muted/20 p-3 lg:grid-cols-[1fr_auto]">
        <div className="space-y-2">
          <div className="text-sm font-medium text-foreground">
            {i18nT("Publish temporary notices across the app.")}
          </div>
          <div className="max-w-3xl text-xs leading-5 text-muted-foreground">
            {i18nT(
              "Broadcasts appear as top-of-page banners across all projects or inside one selected project. Use them for planned maintenance, incidents, and time-bound product notices.",
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant="outline">{i18nT("Global or project-scoped")}</Badge>
            <Badge variant="outline">{i18nT("Plain text only")}</Badge>
            <Badge variant="outline">{i18nT("Session dismissals")}</Badge>
          </div>
        </div>
        <div className="grid min-w-[360px] grid-cols-3 gap-2 text-xs">
          <SummaryTile label={defineSourceText("Live")} value={String(counts.active)} />
          <SummaryTile label={defineSourceText("Scheduled")} value={String(counts.scheduled)} />
          <SummaryTile label={defineSourceText("Expired")} value={String(counts.expired)} />
        </div>
      </div>

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {editing !== null && (
        <div className="border-b border-border bg-background p-3 text-xs">
          <div className="mb-2 font-semibold text-foreground">
            {editing === "new"
              ? i18nT("New broadcast")
              : i18nT("Edit broadcast")}
          </div>
          <div className="space-y-2">
            <textarea
              value={form.message}
              onChange={(e) => setForm({ ...form, message: e.target.value })}
              placeholder={i18nT("Message text (plain text, 2000 char max)")}
              rows={3}
              className="w-full rounded border border-border bg-background p-2 text-xs"
            />
            <div className="flex gap-2">
              <label className="flex flex-1 flex-col gap-0.5">
                <span className="text-muted-foreground">
                  {i18nT("Severity")}
                </span>
                <select
                  value={form.severity}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      severity: e.target.value as FormState["severity"],
                    })
                  }
                  className="rounded border border-border bg-background px-2 py-1"
                >
                  <option value="info">{i18nT("Info")}</option>
                  <option value="warning">{i18nT("Warning")}</option>
                  <option value="critical">{i18nT("Critical")}</option>
                </select>
              </label>
              <label className="flex flex-1 flex-col gap-0.5">
                <span className="text-muted-foreground">
                  {i18nT("Audience")}
                </span>
                <select
                  value={form.target_audience}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      target_audience: e.target
                        .value as FormState["target_audience"],
                    })
                  }
                  className="rounded border border-border bg-background px-2 py-1"
                >
                  <option value="all">
                    {i18nT("Everyone (including anonymous)")}
                  </option>
                  <option value="authenticated">
                    {i18nT("Logged-in users only")}
                  </option>
                  <option value="admins">{i18nT("Admins only")}</option>
                </select>
              </label>
            </div>
            <label className="flex flex-col gap-0.5">
              <span className="text-muted-foreground">{i18nT("Project")}</span>
              <select
                value={form.project_id}
                onChange={(e) =>
                  setForm({
                    ...form,
                    project_id: e.target.value,
                  })
                }
                className="rounded border border-border bg-background px-2 py-1"
              >
                <option value="">{i18nT("All projects")}</option>
                {projects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex gap-2">
              <label className="flex flex-1 flex-col gap-0.5">
                <span className="text-muted-foreground">
                  {i18nT("Starts at (optional)")}
                </span>
                <input
                  type="datetime-local"
                  value={form.starts_at}
                  onChange={(e) =>
                    setForm({ ...form, starts_at: e.target.value })
                  }
                  className="rounded border border-border bg-background px-2 py-1"
                />
              </label>
              <label className="flex flex-1 flex-col gap-0.5">
                <span className="text-muted-foreground">
                  {i18nT("Ends at (optional)")}
                </span>
                <input
                  type="datetime-local"
                  value={form.ends_at}
                  onChange={(e) =>
                    setForm({ ...form, ends_at: e.target.value })
                  }
                  className="rounded border border-border bg-background px-2 py-1"
                />
              </label>
            </div>
            <div className="rounded border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
              {i18nT(
                "Choose Project to limit the banner to one project, or leave it on All projects for a global notice. Audience controls which users in that scope can see it.",
              )}
            </div>
            <label className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={form.dismissible}
                onChange={(e) =>
                  setForm({ ...form, dismissible: e.target.checked })
                }
              />
              <span className="text-muted-foreground">
                {i18nT("User can dismiss (session-scoped)")}
              </span>
            </label>
            <div className="flex justify-end gap-2">
              <Button size="sm" variant="ghost" onClick={cancel}>
                {i18nT("Cancel")}
              </Button>
              <Button size="sm" onClick={save}>
                {i18nT("Save")}
              </Button>
            </div>
          </div>
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-3">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <FilterGroup
            label={defineSourceText("Status")}
            value={statusFilter}
            options={[
              ["all", defineSourceText("All")],
              ["active", defineSourceText("Live")],
              ["scheduled", defineSourceText("Scheduled")],
              ["expired", defineSourceText("Expired")],
            ]}
            onChange={(value) => setStatusFilter(value as StatusFilter)}
          />
          <FilterGroup
            label={defineSourceText("Type")}
            value={severityFilter}
            options={[
              ["all", defineSourceText("All")],
              ["info", defineSourceText("Info")],
              ["warning", defineSourceText("Warning")],
              ["critical", defineSourceText("Critical")],
            ]}
            onChange={(value) => setSeverityFilter(value as SeverityFilter)}
          />
          <FilterGroup
            label={defineSourceText("Audience")}
            value={audienceFilter}
            options={[
              ["all", defineSourceText("Everyone")],
              ["authenticated", defineSourceText("Logged-in")],
              ["admins", defineSourceText("Admins")],
            ]}
            onChange={(value) => setAudienceFilter(value as AudienceFilter)}
          />
          <label className="flex items-center gap-1 rounded border border-border bg-background p-1 text-xs">
            <span className="px-1 text-muted-foreground">
              {i18nT("Project")}
            </span>
            <select
              value={projectFilter}
              onChange={(event) =>
                setProjectFilter(event.target.value as ProjectFilter)
              }
              className="max-w-[220px] rounded border-0 bg-transparent px-2 py-1 text-xs text-foreground outline-none"
            >
              <option value="all">{i18nT("All")}</option>
              <option value="global">{i18nT("Global")}</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
        </div>

        {messages.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 rounded border border-dashed border-border p-8 text-center">
            <IconBell className="h-8 w-8 text-muted-foreground" />
            <div className="text-sm text-muted-foreground">
              {loading
                ? i18nT("Loading...")
                : i18nT("No broadcast messages yet.")}
            </div>
            {!loading && (
              <Button size="sm" onClick={startCreate}>
                <IconPlus className="mr-1 h-3.5 w-3.5" />
                {i18nT("New broadcast")}
              </Button>
            )}
          </div>
        ) : filteredMessages.length === 0 ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {i18nT("No broadcasts match the selected filters.")}
          </div>
        ) : (
          <div className="space-y-2">
            {filteredMessages.map((message) => (
              <BroadcastRow
                key={message.id}
                message={message}
                now={currentTime}
                projectName={message.project_name}
                onEdit={startEdit}
                onDelete={remove}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function BroadcastRow({
  message,
  now,
  projectName,
  onEdit,
  onDelete,
}: {
  message: BroadcastMessage;
  now: Date;
  projectName: string | null;
  onEdit: (message: BroadcastMessage) => void;
  onDelete: (message: BroadcastMessage) => void;
}) {
  const { t: i18nT } = useI18n();
  const status = broadcastStatus(message, now);
  return (
    <div className="rounded border border-border bg-background px-3 py-2">
      <div className="flex items-start gap-3">
        <div className={`mt-0.5 ${severityClass(message.severity)}`}>
          {severityIcon(message.severity)}
        </div>
        <div className="min-w-0 flex-1">
          <div className="whitespace-pre-wrap text-sm text-foreground">
            {message.message}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span
              className={`rounded border px-2 py-0.5 ${statusClass(status)}`}
            >
              {statusLabel(status)}
            </span>
            <span>{severityLabel(message.severity)}</span>
            <span>{audienceLabel(message.target_audience)}</span>
            <span>{projectName ?? i18nT("All projects")}</span>
            <span>
              {message.dismissible ? i18nT("Dismissible") : i18nT("Required")}
            </span>
            <span>
              {message.starts_at
                ? i18nT("Starts {value0}", {
                    value0: formatDate(message.starts_at),
                  })
                : i18nT("Starts now")}
            </span>
            <span>
              {message.ends_at
                ? i18nT("Ends {value0}", {
                    value0: formatDate(message.ends_at),
                  })
                : i18nT("No end time")}
            </span>
          </div>
        </div>
        <div className="flex gap-1">
          <ActionTooltip label={defineSourceText("Edit broadcast")}>
            <button
              onClick={() => onEdit(message)}
              className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
              aria-label={i18nT("Edit broadcast")}
            >
              <IconEdit size={14} />
            </button>
          </ActionTooltip>
          <ActionTooltip label={defineSourceText("Delete broadcast")}>
            <button
              onClick={() => onDelete(message)}
              className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-destructive"
              aria-label={i18nT("Delete broadcast")}
            >
              <IconTrash size={14} />
            </button>
          </ActionTooltip>
        </div>
      </div>
    </div>
  );
}

function FilterGroup({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: [string, string][];
  onChange: (value: string) => void;
}) {
  return (
    <div className="flex items-center gap-1 rounded border border-border bg-background p-1 text-xs">
      <span className="px-1 text-muted-foreground">{label}</span>
      {options.map(([optionValue, optionLabel]) => (
        <button
          key={optionValue}
          type="button"
          onClick={() => onChange(optionValue)}
          className={`rounded px-2 py-1 ${
            value === optionValue
              ? "bg-foreground text-background"
              : "text-muted-foreground hover:bg-surface-hover hover:text-foreground"
          }`}
        >
          {optionLabel}
        </button>
      ))}
    </div>
  );
}

function ActionTooltip({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

function SummaryTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}
