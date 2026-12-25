import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Link } from "react-router-dom";
import { IconPlugConnected, IconRoute } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import type { PillTone } from "@/components/ui/pill-tones";
import { ErrorNote } from "@/components/ui/section";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { connectionHref } from "@/modules/connections/connectionLinks";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { RunAttentionList } from "./RunAttentionList";
import { runHref, type RunAttention } from "./runAttention";
import { RunHealthRow, RunHealthSection, RunTime } from "./RunHealthRow";
import { kindIcon, statusLabel, statusTone } from "./runHealthText";

type Run = {
  id: string;
  kind: string;
  label: string;
  status: string;
  created_at: string;
  resource_id: string | null;
  failed_items: number;
};
type Connection = {
  id: string;
  name: string;
  status: string;
  last_sync_at: string | null;
  last_success_at: string | null;
  consecutive_failures: number;
  latest_sync_status: string | null;
  latest_sync_failed_items: number;
};
type Pipeline = {
  id: string;
  name: string;
  triggers_enabled: boolean;
  latest_status: string | null;
  latest_run_at: string | null;
  last_success_at: string | null;
  next_run_at: string | null;
};
type Page<T> = { available: boolean; items: T[] };
type Runs = { items: Run[]; next_cursor: string | null };

function syncNeedsAttention(connection: Connection): boolean {
  return (
    connection.consecutive_failures > 0 ||
    connection.latest_sync_status === "failed" ||
    connection.latest_sync_failed_items > 0
  );
}

function connectionTone(status: string): PillTone {
  return status === "active" ? "good" : statusTone(status);
}

function Note({ children }: { children: ReactNode }) {
  return (
    <p className="px-4 py-3 text-label text-muted-foreground">{children}</p>
  );
}

function NameLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      to={to}
      className="rounded-sm hover:text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      {children}
    </Link>
  );
}

/** "Last success: 3 hours ago", or "Never" when it has not happened. */
function Stamp({ label, value }: { label: string; value: string | null }) {
  const { t: i18nT } = useI18n();
  return (
    <span className="mr-3 inline-block">
      {label}:{" "}
      {value ? (
        <RunTime value={value} className="text-label" />
      ) : (
        i18nT("Never")
      )}
    </span>
  );
}

function PipelineRows({
  projectId,
  pipelines,
}: {
  projectId: string;
  pipelines: Pipeline[];
}) {
  const { t: i18nT } = useI18n();
  return (
    <ul>
      {pipelines.map((pipeline) => (
        <RunHealthRow
          key={pipeline.id}
          icon={IconRoute}
          title={
            <NameLink
              to={`/projects/${encodeURIComponent(projectId)}/automations/${encodeURIComponent(pipeline.id)}`}
            >
              {pipeline.name}
            </NameLink>
          }
          status={
            <>
              <Pill tone={statusTone(pipeline.latest_status)}>
                {statusLabel(pipeline.latest_status, i18nT)}
              </Pill>
              {!pipeline.triggers_enabled && (
                <Pill tone="warn">{i18nT("Automatic runs paused")}</Pill>
              )}
            </>
          }
          time={<RunTime value={pipeline.latest_run_at} />}
          meta={
            <>
              <Stamp
                label={i18nT("Last success")}
                value={pipeline.last_success_at}
              />
              {pipeline.triggers_enabled && pipeline.next_run_at && (
                <Stamp label={i18nT("Next run")} value={pipeline.next_run_at} />
              )}
            </>
          }
        />
      ))}
    </ul>
  );
}

function ConnectionRows({
  projectId,
  connections,
}: {
  projectId: string;
  connections: Connection[];
}) {
  const { t: i18nT } = useI18n();
  return (
    <ul>
      {connections.map((connection) => (
        <RunHealthRow
          key={connection.id}
          icon={IconPlugConnected}
          title={
            <NameLink to={connectionHref(projectId, connection.id)}>
              {connection.name}
            </NameLink>
          }
          status={
            <>
              <Pill tone={connectionTone(connection.status)}>
                {statusLabel(connection.status, i18nT)}
              </Pill>
              {syncNeedsAttention(connection) && (
                <Pill tone="warn">{i18nT("Sync needs attention")}</Pill>
              )}
            </>
          }
          time={<RunTime value={connection.last_sync_at} />}
          meta={
            <>
              <Stamp
                label={i18nT("Last success")}
                value={connection.last_success_at}
              />
              {connection.latest_sync_status && (
                <span className="mr-3 inline-block">
                  {i18nT("Last sync")}:{" "}
                  {statusLabel(connection.latest_sync_status, i18nT)}
                </span>
              )}
            </>
          }
        />
      ))}
    </ul>
  );
}

function RunTable({ projectId, runs }: { projectId: string; runs: Run[] }) {
  const { t: i18nT } = useI18n();
  return (
    <table className={cn(dataTable.root, "table-fixed")}>
      <thead className={dataTable.head}>
        <tr>
          <th className={dataTable.th}>{i18nT("Run")}</th>
          <th className={cn(dataTable.th, "w-40")}>{i18nT("Status")}</th>
          <th className={cn(dataTable.th, "w-32")}>{i18nT("Started")}</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => {
          const href = runHref(projectId, run.kind, run.id, run.resource_id);
          const KindIcon = kindIcon(run.kind);
          return (
            <tr key={`${run.kind}:${run.id}`} className={dataTable.row}>
              <td className={dataTable.td}>
                <span className="flex min-w-0 items-center gap-2">
                  <KindIcon
                    size={14}
                    aria-hidden
                    className="shrink-0 text-muted-foreground"
                  />
                  <span className="min-w-0 break-words">
                    {href ? (
                      <NameLink to={href}>{run.label}</NameLink>
                    ) : (
                      run.label
                    )}
                  </span>
                </span>
              </td>
              <td className={dataTable.td}>
                <span className="flex flex-wrap items-center gap-1">
                  <Pill tone={statusTone(run.status)}>
                    {statusLabel(run.status, i18nT)}
                  </Pill>
                  {run.failed_items > 0 && (
                    <Pill tone="warn">
                      {i18nT(
                        "{count, plural, one {# item failed} other {# items failed}}",
                        { count: run.failed_items },
                      )}
                    </Pill>
                  )}
                </span>
              </td>
              <td className={dataTable.td}>
                <RunTime value={run.created_at} />
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function RunHealthPanel({
  projectId,
  attention,
}: {
  projectId: string;
  attention: RunAttention;
}) {
  const { t: i18nT } = useI18n();
  const { activeEnvironment } = useProjectBranch();
  const branchId = activeEnvironment?.id ?? null;
  const [connections, setConnections] = useState<Page<Connection> | null>(null);
  const [pipelines, setPipelines] = useState<Page<Pipeline> | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const extended = useRef(false);
  const pageRequest = useRef<AbortController | null>(null);

  const base = `/projects/${encodeURIComponent(projectId)}/activity/run-health`;
  const loadRuns = useCallback(
    async (next: string | null, signal?: AbortSignal) => {
      const params = new URLSearchParams();
      if (filter) params.set("status", filter);
      if (next) params.set("cursor", next);
      const page = await apiFetch<Runs>(`${base}/runs?${params}`, { signal });
      if (signal?.aborted || (!next && extended.current)) return;
      setRuns((previous) => (next ? [...previous, ...page.items] : page.items));
      setCursor(page.next_cursor);
    },
    [base, filter],
  );

  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    setError("");
    setRuns([]);
    setConnections(null);
    setPipelines(null);
    extended.current = false;
    let pending = false;
    let initial = true;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const [connectionPage, pipelinePage] = await Promise.all([
          apiFetch<Page<Connection>>(`${base}/connections`, {
            signal: abort.signal,
          }),
          apiFetch<Page<Pipeline>>(`${base}/pipelines`, {
            signal: abort.signal,
          }),
          extended.current ? Promise.resolve() : loadRuns(null, abort.signal),
        ]);
        if (!abort.signal.aborted) {
          setConnections(connectionPage);
          setPipelines(pipelinePage);
          setError("");
        }
      } catch (cause) {
        if (!abort.signal.aborted) setError(String(cause));
      } finally {
        pending = false;
        if (initial && !abort.signal.aborted) setLoading(false);
        initial = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 15_000);
    return () => {
      window.clearInterval(timer);
      abort.abort();
      pageRequest.current?.abort();
    };
  }, [base, branchId, loadRuns, revision]);

  const loadMore = () => {
    if (!cursor) return;
    setLoading(true);
    setError("");
    extended.current = true;
    const abort = new AbortController();
    pageRequest.current = abort;
    void loadRuns(cursor, abort.signal)
      .catch((cause) => {
        if (!abort.signal.aborted) setError(String(cause));
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
  };

  const failure = error || attention.error;
  return (
    <div className="max-h-[65vh] space-y-3 overflow-auto pr-1">
      <RunAttentionList projectId={projectId} attention={attention} />
      <RunHealthSection
        labelledBy="run-health-pipelines"
        title={i18nT("Pipelines")}
        count={
          pipelines?.available ? <Pill>{pipelines.items.length}</Pill> : null
        }
      >
        {pipelines && !pipelines.available && (
          <Note>{i18nT("You don't have access to pipeline health.")}</Note>
        )}
        {pipelines?.available && !pipelines.items.length && (
          <Note>{i18nT("No pipelines")}</Note>
        )}
        {pipelines?.available && pipelines.items.length > 0 && (
          <PipelineRows projectId={projectId} pipelines={pipelines.items} />
        )}
      </RunHealthSection>
      <RunHealthSection
        labelledBy="run-health-connections"
        title={i18nT("Connections")}
        count={
          connections?.available ? (
            <Pill>{connections.items.length}</Pill>
          ) : null
        }
      >
        {connections && !connections.available && (
          <Note>{i18nT("You don't have access to connection health.")}</Note>
        )}
        {connections?.available && !connections.items.length && (
          <Note>{i18nT("No connections")}</Note>
        )}
        {connections?.available && connections.items.length > 0 && (
          <ConnectionRows
            projectId={projectId}
            connections={connections.items}
          />
        )}
      </RunHealthSection>
      <RunHealthSection
        labelledBy="run-health-runs"
        title={i18nT("Recent runs")}
        actions={
          <select
            aria-label={i18nT("Run status")}
            className="h-8 rounded-lg border bg-background px-2 text-meta"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          >
            <option value="">{i18nT("All statuses")}</option>
            <option value="active">{i18nT("Running and queued")}</option>
            <option value="attention">
              {i18nT("Failed, blocked, or paused")}
            </option>
            <option value="complete">{i18nT("Complete")}</option>
            <option value="cancelled">{i18nT("Cancelled or skipped")}</option>
          </select>
        }
      >
        {runs.length > 0 && <RunTable projectId={projectId} runs={runs} />}
        {!runs.length && !loading && !error && <Note>{i18nT("No runs")}</Note>}
      </RunHealthSection>
      <ErrorNote>{failure}</ErrorNote>
      <div className="flex items-center justify-end gap-2">
        {loading && (
          <span role="status" className="text-label text-muted-foreground">
            {i18nT("Loading")}
          </span>
        )}
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            attention.reload();
            setRevision((value) => value + 1);
          }}
        >
          {failure ? i18nT("Retry") : i18nT("Refresh")}
        </Button>
        {cursor && (
          <Button
            size="sm"
            variant="outline"
            disabled={loading}
            onClick={loadMore}
          >
            {i18nT("Load more")}
          </Button>
        )}
      </div>
    </div>
  );
}
