import type { LocalizedText } from "@/lib/i18n";
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconCircleX,
  IconLoader2,
  IconRefresh,
  IconSearch,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";

interface SearchStatus {
  enabled: boolean;
  reachable: boolean;
  known_kinds: string[];
}

interface KindReindexResult {
  kind: string;
  indexed: number;
  deleted: number;
  failed: number;
  truncated: boolean;
}

interface ReindexResponse {
  enabled: boolean;
  total_indexed: number;
  total_failed: number;
  any_truncated: boolean;
  per_kind: KindReindexResult[];
}

interface QueryStat {
  q: string;
  count: number;
}

interface AnalyticsResponse {
  since: string;
  total_queries: number;
  zero_result_queries: number;
  unique_users: number;
  top_queries: QueryStat[];
  top_zero_result_queries: QueryStat[];
}

const KIND_LABELS: Record<string, LocalizedText> = {
  entity: defineText("Entity"),
  datatable: defineText("Data Table"),
  document: defineText("Document"),
  network_mapping: defineText("Network Mapping"),
  network_workspace: defineText("Network Workspace"),
  published_dataset: defineText("Publication"),
};

export function AdminSearch() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const [selectedKinds, setSelectedKinds] = useState<Set<string>>(new Set());
  const [reindexing, setReindexing] = useState(false);
  const [lastReindex, setLastReindex] = useState<ReindexResponse | null>(null);
  const [analytics, setAnalytics] = useState<AnalyticsResponse | null>(null);
  const [analyticsDays, setAnalyticsDays] = useState(30);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [statusData, analyticsData] = await Promise.all([
        apiFetch<SearchStatus>("/admin/search/status"),
        apiFetch<AnalyticsResponse>(
          `/admin/search/analytics?days=${analyticsDays}`,
        ),
      ]);
      setStatus(statusData);
      setAnalytics(analyticsData);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, [analyticsDays]);

  useEffect(() => {
    load();
  }, [load]);

  const toggleKind = (kind: string) => {
    setSelectedKinds((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  };

  const runReindex = async () => {
    setReindexing(true);
    setError(null);
    try {
      const body =
        selectedKinds.size > 0 ? { kinds: Array.from(selectedKinds) } : {};
      const result = await apiFetch<ReindexResponse>("/admin/search/reindex", {
        method: "POST",
        body: JSON.stringify(body),
      });
      setLastReindex(result);
      if (!result.enabled) {
        toast.warning(
          i18nT("OpenSearch is disabled — enable it in System Config first"),
        );
      } else if (result.total_failed > 0) {
        toast.warning(
          i18nT("Reindexed {value0} ({value1} failed)", {
            value0: result.total_indexed,
            value1: result.total_failed,
          }),
        );
      } else {
        toast.success(
          i18nT("Reindexed {value0} assets", { value0: result.total_indexed }),
        );
      }
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Reindex failed"));
    } finally {
      setReindexing(false);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconSearch className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Search")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-2 py-1 text-xs disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      <Separator />

      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive m-3 rounded border px-3 py-2 text-xs">
          {error}
        </div>
      )}

      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        <section className="border-border bg-muted/20 rounded border p-3">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {i18nT("Status")}
          </h2>
          {status ? (
            <StatusRow status={status} />
          ) : (
            <div className="text-xs text-muted-foreground">
              {i18nT("Loading…")}
            </div>
          )}
        </section>

        <section className="border-border bg-muted/20 rounded border p-3">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {i18nT("Reindex")}
          </h2>
          <p className="text-muted-foreground mb-3 text-caption leading-relaxed">
            {i18nT(
              "Walks every asset in Postgres and pushes current state into OpenSearch. Needed after first-enable (the CDC indexer only catches new changes) or after a mapping change. Idempotent — re-runs are safe. Pick specific kinds to scope, or leave all unchecked for a full reindex.",
            )}
          </p>
          <div className="mb-3 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
            {(status?.known_kinds ?? []).map((kind) => (
              <label
                key={kind}
                className="border-border hover:bg-surface-hover flex cursor-pointer items-center gap-1.5 rounded border px-2 py-1 text-xs"
              >
                <input
                  type="checkbox"
                  checked={selectedKinds.has(kind)}
                  onChange={() => toggleKind(kind)}
                />
                <span>{i18nT(KIND_LABELS[kind] ?? kind)}</span>
              </label>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              onClick={runReindex}
              disabled={reindexing || !status?.enabled}
              data-testid="reindex-run"
            >
              {reindexing ? (
                <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <IconRefresh className="mr-1 h-3.5 w-3.5" />
              )}
              {selectedKinds.size > 0
                ? i18nT(
                    "{count, plural, one {Reindex # kind} other {Reindex # kinds}}",
                    { count: selectedKinds.size },
                  )
                : i18nT("Reindex all")}
            </Button>
            {!status?.enabled && (
              <span className="text-muted-foreground text-caption">
                {i18nT("OpenSearch is disabled — enable it in System Config")}
              </span>
            )}
          </div>
          {lastReindex && (
            <div className="mt-3 rounded border border-border bg-background p-2 text-xs">
              <div className="mb-1 flex items-center gap-2 text-muted-foreground">
                <span>
                  {i18nRich("Last run: <tag0> {value0} indexed</tag0>", {
                    value0: lastReindex.total_indexed,
                    tag0: (chunks) => (
                      <span className="text-foreground">{chunks}</span>
                    ),
                  })}
                  {lastReindex.total_failed > 0 && (
                    <span className="text-destructive">
                      {i18nRich("· {value0} failed", {
                        value0: lastReindex.total_failed,
                      })}
                    </span>
                  )}
                  {lastReindex.any_truncated && (
                    <span className="text-amber-500">
                      {i18nRich("· truncated (re-run to continue)")}
                    </span>
                  )}
                </span>
              </div>
              <table className="w-full font-mono">
                <thead>
                  <tr className="text-muted-foreground">
                    <th className="py-1 text-left">{i18nT("Kind")}</th>
                    <th className="py-1 text-right">{i18nT("Indexed")}</th>
                    <th className="py-1 text-right">{i18nT("Deleted")}</th>
                    <th className="py-1 text-right">{i18nT("Failed")}</th>
                  </tr>
                </thead>
                <tbody>
                  {lastReindex.per_kind.map((r) => (
                    <tr key={r.kind} className="border-t border-border">
                      <td className="py-1">{i18nT(KIND_LABELS[r.kind] ?? r.kind)}</td>
                      <td className="py-1 text-right text-foreground">
                        {r.indexed}
                      </td>
                      <td className="py-1 text-right text-muted-foreground">
                        {r.deleted}
                      </td>
                      <td
                        className={`py-1 text-right ${
                          r.failed > 0
                            ? "text-destructive"
                            : "text-muted-foreground"
                        }`}
                      >
                        {r.failed}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="border-border bg-muted/20 rounded border p-3">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {i18nT("Analytics")}
            </h2>
            <label className="flex items-center gap-1.5 text-caption text-muted-foreground">
              {i18nRich("Window")}
              <select
                value={analyticsDays}
                onChange={(e) => setAnalyticsDays(Number(e.target.value))}
                className="rounded border border-border bg-background px-1.5 py-0.5 text-caption"
              >
                <option value={7}>{i18nT("7 days")}</option>
                <option value={30}>{i18nT("30 days")}</option>
                <option value={90}>{i18nT("90 days")}</option>
              </select>
            </label>
          </div>
          {analytics ? (
            <AnalyticsBody data={analytics} />
          ) : (
            <div className="text-xs text-muted-foreground">
              {i18nT("Loading…")}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function StatusRow({ status }: { status: SearchStatus }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (!status.enabled) {
    return (
      <div className="flex items-center gap-2 text-xs">
        <IconCircleX className="h-4 w-4 text-muted-foreground" />
        {i18nRich(
          "<tag2> Disabled. Set <tag0> {value0} </tag0> in System Config to enable, then restart the api (<tag1> {value1} </tag1> ) so every worker picks up the flag.</tag2>",
          {
            value0: i18nT("opensearch_enabled"),
            tag0: (chunks) => (
              <code className="rounded bg-muted px-1">{chunks}</code>
            ),
            value1: i18nT("docker compose restart api"),
            tag1: (chunks) => (
              <code className="rounded bg-muted px-1">{chunks}</code>
            ),
            tag2: (chunks) => (
              <span className="text-muted-foreground">{chunks}</span>
            ),
          },
        )}
      </div>
    );
  }
  if (!status.reachable) {
    return (
      <div className="flex items-center gap-2 text-xs">
        <IconAlertTriangle className="h-4 w-4 text-amber-500" />
        <span className="text-muted-foreground">
          {i18nT(
            "Enabled, but the cluster didn't respond to ping. Check the URL / credentials in System Config, or whether the OpenSearch container is running.",
          )}
        </span>
      </div>
    );
  }
  return (
    <div className="flex items-center gap-2 text-xs">
      <IconCircleCheck className="h-4 w-4 text-green-500" />
      {i18nRich(
        "<tag1> Connected. <tag0>{value0}</tag0> asset kinds indexable.</tag1>",
        {
          value0: status.known_kinds.length,
          tag0: (chunks) => <span className="text-foreground">{chunks}</span>,
          tag1: (chunks) => (
            <span className="text-muted-foreground">{chunks}</span>
          ),
        },
      )}
    </div>
  );
}

function AnalyticsBody({ data }: { data: AnalyticsResponse }) {
  const { t: i18nT } = useI18n();
  const zeroRate =
    data.total_queries === 0
      ? 0
      : Math.round((data.zero_result_queries / data.total_queries) * 100);
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 gap-2 text-xs">
        <StatCard label={defineSourceText("Total queries")} value={data.total_queries} />
        <StatCard label={defineSourceText("Unique users")} value={data.unique_users} />
        <StatCard
          label={defineSourceText("Zero-result")}
          value={`${data.zero_result_queries} (${zeroRate}%)`}
          warn={zeroRate >= 30}
        />
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <QueryList title={i18nT("Top queries")} rows={data.top_queries} />
        <QueryList
          title={i18nT("Top zero-result queries")}
          rows={data.top_zero_result_queries}
          empty="None"
        />
      </div>
    </div>
  );
}

function StatCard({
  label,
  value,
}: {
  label: string;
  value: number | string;
  warn?: boolean;
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}

function QueryList({
  title,
  rows,
  empty = "No queries yet",
}: {
  title: string;
  rows: QueryStat[];
  empty?: string;
}) {
  return (
    <div className="rounded border border-border bg-background">
      <div className="border-b border-border px-2 py-1.5 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </div>
      {rows.length === 0 ? (
        <div className="px-2 py-3 text-caption text-muted-foreground">
          {empty}
        </div>
      ) : (
        <ul className="max-h-64 overflow-y-auto">
          {rows.map((row, i) => (
            <li
              key={`${i}:${row.q}`}
              className="flex items-center justify-between border-b border-border px-2 py-1 text-xs last:border-b-0"
            >
              <span
                className="truncate font-mono text-foreground"
                title={row.q}
              >
                {row.q}
              </span>
              <span className="ml-2 shrink-0 text-muted-foreground">
                {row.count}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
