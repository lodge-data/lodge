/**
 * Admin dashboard for realtime collaboration: dependency health checks,
 * active connection counts grouped by tenant + project, and a manual
 * stale-cleanup trigger. Surfaces what backend already exposes via
 * `/api/admin/realtime/*` — those endpoints existed since C13/A11 but
 * had no operator-facing UI.
 */

import {
  IconAlertTriangle,
  IconBolt,
  IconCheck,
  IconHammer,
  IconRefresh,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

interface RealtimeHealthCheck {
  name: string;
  ok: boolean;
  detail?: string | null;
  action?: string | null;
}

interface RealtimeHealthResponse {
  ok: boolean;
  checked_at: string;
  checks: RealtimeHealthCheck[];
}

interface RealtimeConnectionMetric {
  tenant_id: string | null;
  project_id: string;
  project_name: string | null;
  active_connections: number;
}

interface RealtimeConnectionMetricsResponse {
  checked_at: string;
  stale_after_seconds: number;
  active_connections: number;
  by_project: RealtimeConnectionMetric[];
}

interface RealtimeStaleCleanupResponse {
  cutoff: string;
  cleaned: number;
}

interface CollabStateIssue {
  collab_document_id: string;
  project_id: string;
  project_name: string | null;
  asset_kind: string;
  asset_id: string;
  asset_display_name: string | null;
  doc_key: string;
  hocuspocus_name: string;
  materialized_text_length: number;
  ydoc_state_bytes: number;
  last_persisted_at: string | null;
  updated_at: string;
}

interface CollabStateAuditResponse {
  issue_type: string;
  total: number;
  issues: CollabStateIssue[];
}

interface CollabStateRepairResponse {
  dry_run: boolean;
  repaired: string[];
  skipped: string[];
}

export function AdminRealtime() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [health, setHealth] = useState<RealtimeHealthResponse | null>(null);
  const [metrics, setMetrics] =
    useState<RealtimeConnectionMetricsResponse | null>(null);
  const [collabAudit, setCollabAudit] =
    useState<CollabStateAuditResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const failedChecks = health?.checks.filter((check) => !check.ok) ?? [];

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [healthRes, metricsRes, collabRes] = await Promise.all([
        apiFetch<RealtimeHealthResponse>("/admin/realtime/health"),
        apiFetch<RealtimeConnectionMetricsResponse>(
          "/admin/realtime/connections/metrics",
        ),
        apiFetch<CollabStateAuditResponse>(
          "/admin/realtime/collab-state/audit",
        ),
      ]);
      setHealth(healthRes);
      setMetrics(metricsRes);
      setCollabAudit(collabRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    // Refresh every 30s to keep the connection counts fresh without
    // making the operator hit the button. Aligns with AdminSystemHealth.
    const interval = setInterval(() => void load(), 30000);
    return () => clearInterval(interval);
  }, [load]);

  const repairCollabState = useCallback(async () => {
    if (!collabAudit || collabAudit.issues.length === 0) return;
    if (
      !(await confirm({
        title: defineText("Repair {value0} collab state issue{value1}?", {
          value0: collabAudit.issues.length,
          value1: collabAudit.issues.length === 1 ? "" : "s",
        }),
        description: i18nT(
          "Clears empty Yjs state on these documents so the next realtime load reseeds from materialized text. The connected client will reconnect; uncommitted edits in flight may be discarded.",
        ),
        confirmLabel: i18nT("Repair"),
        variant: "destructive",
      }))
    )
      return;
    setRepairing(true);
    try {
      const res = await apiFetch<CollabStateRepairResponse>(
        "/admin/realtime/collab-state/repair-empty-ydoc",
        {
          method: "POST",
          body: JSON.stringify({
            collab_document_ids: collabAudit.issues.map(
              (issue) => issue.collab_document_id,
            ),
            dry_run: false,
          }),
        },
      );
      toast.success(
        i18nT(
          "{count, plural, one {Repaired # document.} other {Repaired # documents.}}",
          { count: res.repaired.length },
        ),
      );
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Repair failed"));
    } finally {
      setRepairing(false);
    }
  }, [collabAudit, confirm, i18nT, load]);

  const cleanupStale = useCallback(async () => {
    setCleaning(true);
    try {
      const res = await apiFetch<RealtimeStaleCleanupResponse>(
        "/admin/realtime/connections/cleanup-stale",
        { method: "POST" },
      );
      toast.success(
        res.cleaned === 0
          ? i18nT("No stale connections to clean.")
          : i18nT(
              "{count, plural, one {Marked # connection disconnected.} other {Marked # connections disconnected.}}",
              { count: res.cleaned },
            ),
      );
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Cleanup failed"));
    } finally {
      setCleaning(false);
    }
  }, [i18nT, load]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconBolt className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Realtime")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="xs"
            onClick={cleanupStale}
            disabled={loading || cleaning}
          >
            <IconTrash className={cleaning ? "animate-pulse" : undefined} />
            {i18nT("Clean stale")}
          </Button>
          <Button
            variant="outline"
            size="xs"
            onClick={() => void load()}
            disabled={loading}
          >
            <IconRefresh className={loading ? "animate-spin" : undefined} />
            {i18nT("Refresh")}
          </Button>
        </div>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {failedChecks.length > 0 && (
          <div className="rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
            <div className="flex items-start gap-2">
              <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <div className="font-semibold">
                  {i18nT("Realtime is not fully available.")}
                </div>
                <div className="mt-0.5">
                  {i18nT(
                    "Fix the failed dependency checks below, then refresh this page. Each failed check includes the next configuration step.",
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        <section>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {i18nT("Dependencies")}
          </h2>
          {!health ? (
            <div className="rounded border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
              {i18nT("Loading…")}
            </div>
          ) : (
            <div className="grid gap-2 md:grid-cols-2">
              {health.checks.map((check) => (
                <HealthCheckCard key={check.name} check={check} />
              ))}
            </div>
          )}
        </section>

        <section>
          <div className="mb-2 flex items-baseline justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {i18nT("Active connections")}
            </h2>
            {metrics && (
              <div className="text-caption text-muted-foreground">
                {i18nRich("{value0} total · stale cutoff {value1} s", {
                  value0:
                    metrics.active_connections.toLocaleString(
                      getActiveLocale(),
                    ),
                  value1: metrics.stale_after_seconds,
                })}
              </div>
            )}
          </div>
          {!metrics ? (
            <div className="rounded border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
              {i18nT("Loading…")}
            </div>
          ) : metrics.by_project.length === 0 ? (
            <div className="rounded border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
              {i18nT("No active connections.")}
            </div>
          ) : (
            <div className="overflow-x-auto rounded border border-border">
              <table className="w-full text-xs">
                <thead className="bg-muted/30">
                  <tr>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Tenant")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Project")}
                    </th>
                    <th className="px-3 py-2 text-right font-semibold text-muted-foreground">
                      {i18nT("Connections")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.by_project.map((row) => (
                    <tr
                      key={`${row.tenant_id ?? "none"}:${row.project_id}`}
                      className="border-t border-border"
                    >
                      <td
                        className="px-3 py-1.5 font-mono text-caption text-muted-foreground"
                        title={row.tenant_id ?? i18nT("single-tenant")}
                      >
                        {row.tenant_id
                          ? row.tenant_id.slice(0, 8)
                          : i18nT("single-tenant")}
                      </td>
                      <td
                        className="px-3 py-1.5 text-caption text-foreground"
                        title={row.project_id}
                      >
                        <div className="font-medium">
                          {row.project_name ?? i18nT("Unknown project")}
                        </div>
                        <div className="font-mono text-caption text-muted-foreground">
                          {row.project_id.slice(0, 8)}
                        </div>
                      </td>
                      <td className="px-3 py-1.5 text-right font-mono">
                        {row.active_connections.toLocaleString(
                          getActiveLocale(),
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section>
          <div className="mb-2 flex items-baseline justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {i18nT("Collab state issues")}
            </h2>
            {collabAudit && (
              <div className="flex items-center gap-2">
                {i18nRich(
                  "<tag0>{count, plural, one {# document with empty Yjs state} other {# documents with empty Yjs state}}</tag0>",
                  {
                    count: collabAudit.total,
                    tag0: (chunks) => (
                      <span className="text-caption text-muted-foreground">
                        {chunks}
                      </span>
                    ),
                  },
                )}
                {collabAudit.total > 0 && (
                  <Button
                    variant="destructive"
                    size="xs"
                    onClick={repairCollabState}
                    disabled={repairing || loading}
                    data-testid="collab-state-repair"
                  >
                    <IconHammer
                      className={repairing ? "animate-pulse" : undefined}
                    />
                    {i18nRich("Repair all")}
                  </Button>
                )}
              </div>
            )}
          </div>
          {!collabAudit ? (
            <div className="rounded border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
              {i18nT("Loading…")}
            </div>
          ) : collabAudit.issues.length === 0 ? (
            <div className="rounded border border-emerald-500/20 bg-emerald-500/5 p-4 text-center text-xs text-emerald-600 dark:text-emerald-400">
              {i18nT("No empty-Yjs-state documents detected.")}
            </div>
          ) : (
            <div className="overflow-x-auto rounded border border-amber-500/30 bg-amber-500/5">
              <table className="w-full text-xs">
                <thead className="bg-amber-500/10 text-amber-700 dark:text-amber-400">
                  <tr>
                    <th className="px-3 py-2 text-left font-semibold">
                      {i18nT("Asset")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold">
                      {i18nT("Doc key")}
                    </th>
                    <th className="px-3 py-2 text-right font-semibold">
                      {i18nT("Materialized")}
                    </th>
                    <th className="px-3 py-2 text-right font-semibold">
                      {i18nT("Yjs bytes")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold">
                      {i18nT("Last persisted")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {collabAudit.issues.map((issue) => (
                    <tr
                      key={issue.collab_document_id}
                      className="border-t border-amber-500/20"
                    >
                      <td
                        className="px-3 py-1.5 text-caption text-foreground"
                        title={issue.asset_id}
                      >
                        <div className="flex items-center gap-2">
                          <AssetRuntimeLogo assetKind={issue.asset_kind} />
                          <div className="min-w-0">
                            <div className="truncate font-medium">
                              {issue.asset_display_name ??
                                i18nT("Unknown asset")}
                            </div>
                            <div className="truncate text-caption text-muted-foreground">
                              {issue.project_name ?? i18nT("Unknown project")} ·{" "}
                              <span className="font-mono">
                                {issue.asset_kind} ·{" "}
                                {issue.asset_id.slice(0, 8)}
                              </span>
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-1.5 font-mono text-caption text-muted-foreground">
                        {issue.doc_key}
                      </td>
                      <td className="px-3 py-1.5 text-right font-mono">
                        {i18nT("{value0} chars", {
                          value0:
                            issue.materialized_text_length.toLocaleString(
                              getActiveLocale(),
                            ),
                        })}
                      </td>
                      <td className="px-3 py-1.5 text-right font-mono">
                        {issue.ydoc_state_bytes}
                      </td>
                      <td className="px-3 py-1.5 text-caption text-muted-foreground">
                        {issue.last_persisted_at
                          ? new Date(issue.last_persisted_at).toLocaleString(
                              getActiveLocale(),
                            )
                          : i18nT("never")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function HealthCheckCard({ check }: { check: RealtimeHealthCheck }) {
  return (
    <div
      className={`flex items-start gap-2 rounded border p-2 text-xs ${
        check.ok
          ? "border-emerald-500/40 bg-emerald-500/5"
          : "border-destructive/40 bg-destructive/5"
      }`}
    >
      {check.ok ? (
        <IconCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
      ) : (
        <IconX className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
      )}
      <div className="min-w-0">
        <div className="font-mono text-caption text-foreground">
          {check.name}
        </div>
        {check.detail && (
          <div className="mt-0.5 break-words text-caption text-muted-foreground">
            {check.detail}
          </div>
        )}
        {!check.ok && check.action && (
          <div className="mt-1 rounded border border-amber-500/30 bg-amber-500/5 px-2 py-1 text-caption text-amber-800 dark:text-amber-300">
            {check.action}
          </div>
        )}
      </div>
    </div>
  );
}

function AssetRuntimeLogo({ assetKind }: { assetKind: string }) {
  const Logo = ASSET_KIND_LOGOS[assetKind as keyof typeof ASSET_KIND_LOGOS];
  return Logo ? (
    <Logo className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
  ) : (
    <IconBolt className="h-4 w-4 shrink-0 text-muted-foreground" />
  );
}
