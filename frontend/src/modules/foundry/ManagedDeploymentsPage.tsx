import {
  IconAlertTriangle,
  IconCheck,
  IconExternalLink,
  IconRefresh,
  IconServer,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { formatDateTime } from "@/lib/format";
import { defineSourceText, useI18n } from "@/lib/i18n";

type DeploymentStatus = "operational" | "degraded" | "down" | "unknown";
type ProbeState = "ok" | "warn" | "fail";

interface DeploymentProbeResult {
  name: string;
  url: string;
  state: ProbeState;
  status_code: number | null;
  latency_ms: number | null;
  detail: string | null;
}

interface ManagedDeployment {
  slug: string;
  name: string;
  base_url: string;
  environment: string;
  region: string | null;
  plan: string | null;
  customer: string | null;
  notes: string | null;
  status: DeploymentStatus;
  checked_at: string;
  checks: DeploymentProbeResult[];
  git_sha: string | null;
  api_version: string | null;
}

interface ManagedDeploymentSnapshot {
  checked_at: string;
  summary: Record<DeploymentStatus | "total", number>;
  deployments: ManagedDeployment[];
  links: {
    sentry_url: string | null;
    grafana_url: string | null;
    uptime_url: string | null;
    status_url: string | null;
  };
  configuration_errors: string[];
  control_plane_git_sha: string | null;
}

const statusTone: Record<DeploymentStatus, string> = {
  operational: "border-emerald-500/40 bg-emerald-500/5 text-emerald-700",
  degraded: "border-amber-500/40 bg-amber-500/5 text-amber-700",
  down: "border-destructive/40 bg-destructive/5 text-destructive",
  unknown: "border-border bg-muted/30 text-muted-foreground",
};

const probeTone: Record<ProbeState, string> = {
  ok: "text-emerald-600",
  warn: "text-amber-600",
  fail: "text-destructive",
};

function StatusPill({ status }: { status: DeploymentStatus }) {
  return (
    <span
      className={`inline-flex items-center rounded border px-2 py-0.5 text-caption font-medium uppercase ${statusTone[status]}`}
    >
      {status}
    </span>
  );
}

/** Deployed commit chip: green "current" when it matches the control
 * plane's own SHA (which tracks main), amber "behind" otherwise. Fleet
 * entries without a monitor api_key have no build info and render
 * nothing. */
function BuildBadge({
  gitSha,
  apiVersion,
  controlPlaneSha,
}: {
  gitSha: string | null;
  apiVersion: string | null;
  controlPlaneSha: string | null;
}) {
  const { t: i18nT } = useI18n();
  if (!gitSha) return null;
  const short = gitSha.slice(0, 9);
  const comparable = Boolean(controlPlaneSha);
  const current = comparable && gitSha === controlPlaneSha;
  const tone = !comparable
    ? "border-border bg-muted/30 text-muted-foreground"
    : current
      ? "border-emerald-500/40 bg-emerald-500/5 text-emerald-700"
      : "border-amber-500/40 bg-amber-500/5 text-amber-700";
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-2 py-1 font-mono ${tone}`}
      title={i18nT("{value0}{value1}", {
        value0: gitSha,
        value1: apiVersion ? ` (v${apiVersion})` : "",
      })}
    >
      {short}
      {comparable ? (current ? i18nT("current") : i18nT("behind")) : ""}
    </span>
  );
}

function ProbeIcon({ state }: { state: ProbeState }) {
  if (state === "ok") return <IconCheck size={14} className={probeTone.ok} />;
  if (state === "warn")
    return <IconAlertTriangle size={14} className={probeTone.warn} />;
  return <IconX size={14} className={probeTone.fail} />;
}

function SummaryTile({
  label,
  value,
}: {
  label: string;
  value: number;
  tone?: DeploymentStatus;
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-semibold text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}

function ExternalLink({ href, label }: { href: string | null; label: string }) {
  if (!href) return null;
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-surface-hover hover:text-foreground"
    >
      {label}
      <IconExternalLink size={12} />
    </a>
  );
}

export function ManagedDeploymentsPage() {
  const { t: i18nT } = useI18n();
  const [snapshot, setSnapshot] = useState<ManagedDeploymentSnapshot | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ManagedDeploymentSnapshot>(
        "/foundry/managed-deployments",
      );
      setSnapshot(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load deployments"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const interval = window.setInterval(load, 60000);
    return () => window.clearInterval(interval);
  }, [load]);

  const hasExternalLinks = useMemo(() => {
    if (!snapshot) return false;
    return Object.values(snapshot.links).some(Boolean);
  }, [snapshot]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconServer className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Managed Deployments")}
          </h1>
        </div>
        <Button variant="ghost" size="sm" onClick={load} disabled={loading}>
          <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
        </Button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {!snapshot ? (
          <div className="text-sm text-muted-foreground">
            {i18nT("Loading...")}
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-muted-foreground">
                {i18nT("Checked {value0}", {
                  value0: formatDateTime(snapshot.checked_at),
                })}
              </p>
              {hasExternalLinks && (
                <div className="flex flex-wrap items-center gap-2">
                  <ExternalLink
                    href={snapshot.links.sentry_url}
                    label={defineSourceText("Sentry")}
                  />
                  <ExternalLink
                    href={snapshot.links.grafana_url}
                    label={defineSourceText("Grafana")}
                  />
                  <ExternalLink
                    href={snapshot.links.uptime_url}
                    label={defineSourceText("Uptime")}
                  />
                  <ExternalLink
                    href={snapshot.links.status_url}
                    label={defineSourceText("Status")}
                  />
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
              <SummaryTile label={defineSourceText("Total")} value={snapshot.summary.total} />
              <SummaryTile
                label={defineSourceText("Operational")}
                value={snapshot.summary.operational}
                tone="operational"
              />
              <SummaryTile
                label={defineSourceText("Degraded")}
                value={snapshot.summary.degraded}
                tone="degraded"
              />
              <SummaryTile
                label={defineSourceText("Down")}
                value={snapshot.summary.down}
                tone="down"
              />
              <SummaryTile
                label={defineSourceText("Unknown")}
                value={snapshot.summary.unknown}
                tone="unknown"
              />
            </div>

            {snapshot.configuration_errors.length > 0 && (
              <div className="space-y-1 rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-700">
                {snapshot.configuration_errors.map((configError) => (
                  <div key={configError} className="flex items-start gap-2">
                    <IconAlertTriangle size={14} className="mt-0.5 shrink-0" />
                    <span>{configError}</span>
                  </div>
                ))}
              </div>
            )}

            {snapshot.deployments.length === 0 ? (
              <div className="rounded border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
                {i18nT(
                  "Set LODGE_MANAGED_DEPLOYMENTS_JSON or LODGE_FRONTEND_URL to monitor deployments.",
                )}
              </div>
            ) : (
              <div className="space-y-3">
                {snapshot.deployments.map((deployment) => (
                  <section
                    key={deployment.slug}
                    className="rounded border border-border bg-card"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-3 py-3">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-sm font-semibold text-foreground">
                            {deployment.name}
                          </h2>
                          <StatusPill status={deployment.status} />
                        </div>
                        <a
                          href={deployment.base_url}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-1 inline-flex max-w-full items-center gap-1 truncate text-xs text-muted-foreground hover:text-foreground"
                        >
                          {deployment.base_url}
                          <IconExternalLink size={12} className="shrink-0" />
                        </a>
                      </div>
                      <div className="flex flex-wrap justify-end gap-2 text-caption text-muted-foreground">
                        <span className="rounded bg-muted px-2 py-1">
                          {deployment.environment}
                        </span>
                        {deployment.region && (
                          <span className="rounded bg-muted px-2 py-1">
                            {deployment.region}
                          </span>
                        )}
                        {deployment.plan && (
                          <span className="rounded bg-muted px-2 py-1">
                            {deployment.plan}
                          </span>
                        )}
                        {deployment.customer && (
                          <span className="rounded bg-muted px-2 py-1">
                            {deployment.customer}
                          </span>
                        )}
                        <BuildBadge
                          gitSha={deployment.git_sha}
                          apiVersion={deployment.api_version}
                          controlPlaneSha={
                            snapshot?.control_plane_git_sha ?? null
                          }
                        />
                      </div>
                    </div>

                    {deployment.notes && (
                      <p className="border-b border-border px-3 py-2 text-xs text-muted-foreground">
                        {deployment.notes}
                      </p>
                    )}

                    <div className="divide-y divide-border">
                      {deployment.checks.map((check) => (
                        <div
                          key={check.name}
                          className="grid gap-2 px-3 py-2 text-xs md:grid-cols-[160px_1fr_90px_90px]"
                        >
                          <div className="flex items-center gap-2 font-medium text-foreground">
                            <ProbeIcon state={check.state} />
                            {check.name.replace(/_/g, " ")}
                          </div>
                          <a
                            href={check.url}
                            target="_blank"
                            rel="noreferrer"
                            className="min-w-0 truncate font-mono text-muted-foreground hover:text-foreground"
                          >
                            {check.url}
                          </a>
                          <div className="tabular-nums text-muted-foreground">
                            {check.status_code ?? i18nT("network")}
                          </div>
                          <div className="text-right tabular-nums text-muted-foreground">
                            {check.latency_ms == null
                              ? "-"
                              : i18nT("{value0} ms", {
                                  value0: check.latency_ms,
                                })}
                          </div>
                          {check.detail && (
                            <div className="md:col-start-2 md:col-span-3 text-muted-foreground">
                              {check.detail}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
