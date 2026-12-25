import {
  IconAlertTriangle,
  IconCheck,
  IconClock,
  IconCoin,
  IconDatabase,
  IconFileSearch,
  IconFolder,
  IconRefresh,
  IconShieldCheck,
  IconTrash,
  IconUsers,
  IconX,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { WaitingCount } from "@/modules/viewAs/TabWithCount";
import { ACCESS_CONTROL_PATH } from "@/modules/viewAs/unapprovedChanges";
import { useUnapprovedCounts } from "@/modules/viewAs/useUnapprovedCounts";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { Separator } from "@/components/ui/separator";
import {
  formatDateTime,
  formatNumber,
  formatUsd,
  formatUptime,
} from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  useAdminDashboardMetrics,
  type HealthCheck,
} from "./useAdminDashboardMetrics";
import { adminNavGroupsFor } from "./adminNav";
import { defineSourceText, useI18n } from "@/lib/i18n";

type Tone = "neutral" | "ok" | "warn" | "bad";

interface StatTileProps {
  label: string;
  value: string;
  hint?: string;
  tone?: Tone;
  to?: string;
  icon?: React.ElementType;
}

function StatTile({ label, value, hint, to, icon: Icon }: StatTileProps) {
  const inner = (
    <div
      className={cn(
        "h-full min-w-0 border-l border-border/80 px-3 py-1 transition-colors",
        to && "hover:bg-surface-hover",
      )}
    >
      <div className="flex items-center gap-1.5 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
        {Icon && <Icon className="h-3 w-3" />}
        <span className="truncate">{label}</span>
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
      {hint && (
        <div className="mt-0.5 truncate text-caption text-muted-foreground">
          {hint}
        </div>
      )}
    </div>
  );

  return to ? (
    <Link to={to} className="block">
      {inner}
    </Link>
  ) : (
    inner
  );
}

function DependencyPill({ check }: { check: HealthCheck }) {
  const ok = check.ok;
  return (
    <div
      className={cn(
        "flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs",
        ok
          ? "border-emerald-500/40 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300"
          : "border-destructive/40 bg-destructive/5 text-destructive",
      )}
      title={check.detail ?? undefined}
    >
      {ok ? <IconCheck className="h-3 w-3" /> : <IconX className="h-3 w-3" />}
      <span className="font-mono lowercase">{check.name}</span>
    </div>
  );
}

export function AdminDashboard() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { access } = useAdminAccess();
  const isSystemAdmin = access.systemAdmin;
  const unapproved = useUnapprovedCounts(null, !isSystemAdmin);
  const { health, usage, scheduled, auditChain, loading, errors, load } =
    useAdminDashboardMetrics(
      isSystemAdmin,
      access.entitlements.audit_log,
    );

  const totalSpend = usage
    ? usage.users.reduce((sum, u) => sum + u.total_cost_usd, 0)
    : null;
  const overQuotaCount = usage
    ? usage.users.filter(
        (u) => u.total_cost_usd >= usage.max_monthly_cost_usd_per_user,
      ).length
    : null;
  const failedTaskCount = scheduled
    ? scheduled.tasks.filter(
        (t) => t.enabled && t.last_status && t.last_status !== "ok",
      ).length
    : null;
  const failingChecks = health?.checks.filter((c) => !c.ok) ?? [];

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconShieldCheck className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Admin Dashboard")}
          </h1>
        </div>
        {isSystemAdmin && (
          <button
            onClick={load}
            disabled={loading}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
            {i18nRich("Refresh")}
          </button>
        )}
      </div>
      <Separator />

      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto flex max-w-6xl flex-col gap-6">
          {failingChecks.length > 0 && (
            <div className="flex items-start gap-2 rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
              <IconAlertTriangle className="h-4 w-4 shrink-0" />
              <div>
                <span className="font-semibold">
                  {i18nT(
                    "{count, plural, one {# dependency check failing:} other {# dependency checks failing:}}",
                    {
                      count: failingChecks.length,
                    },
                  )}
                </span>{" "}
                {failingChecks.map((c) => c.name).join(", ")}.{" "}
                <Link to="/admin/system" className="underline">
                  {i18nT("Inspect on System Health →")}
                </Link>
              </div>
            </div>
          )}

          {health?.debug && (
            <div className="flex items-start gap-2 rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-700 dark:text-amber-300">
              <IconAlertTriangle className="h-4 w-4 shrink-0" />
              <span>
                {i18nT(
                  "Debug mode is ON. Don't run with this enabled in production — it exposes verbose error messages and disables some safeguards.",
                )}
              </span>
            </div>
          )}

          {errors.length > 0 && (
            <div className="rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
              {i18nRich("Some metrics failed to load: {value0}", {
                value0: errors.join("; "),
              })}
            </div>
          )}

          {isSystemAdmin && (
            <>
              <section>
                <div className="mb-2 flex items-center justify-between">
                  <h2 className="text-xs font-semibold text-muted-foreground">
                    {i18nT("At a glance")}
                  </h2>
                  {health && (
                    <span className="text-caption text-muted-foreground">
                      {i18nRich("{value0} · uptime {value1}", {
                        value0: health.app_name,
                        value1: formatUptime(health.uptime_seconds),
                      })}
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-6">
                  <StatTile
                    label={defineSourceText("Users")}
                    value={formatNumber(health?.counters.users)}
                    to="/admin/users"
                    icon={IconUsers}
                  />
                  <StatTile
                    label={defineSourceText("Projects")}
                    value={formatNumber(health?.counters.projects)}
                    to="/admin/projects"
                    icon={IconFolder}
                  />
                  <StatTile
                    label={defineSourceText("Active docs")}
                    value={formatNumber(health?.counters.documents_active)}
                    to="/admin/projects"
                    icon={IconDatabase}
                  />
                  <StatTile
                    label={defineSourceText("Soft-deleted")}
                    value={formatNumber(health?.counters.documents_deleted)}
                    hint={defineSourceText("awaiting retention purge")}
                    tone={
                      (health?.counters.documents_deleted ?? 0) > 0
                        ? "warn"
                        : "neutral"
                    }
                    to="/admin/asset-restore"
                    icon={IconTrash}
                  />
                  <StatTile
                    label={defineSourceText("Audit events")}
                    value={formatNumber(health?.counters.audit_events_total)}
                    to="/admin/audit"
                    icon={IconFileSearch}
                  />
                  <StatTile
                    label={defineSourceText("Token usage rows")}
                    value={formatNumber(health?.counters.token_usage_rows)}
                    to="/admin/usage"
                    icon={IconCoin}
                  />
                </div>
              </section>

              <section>
                <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
                  {i18nT("Needs attention")}
                </h2>
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <StatTile
                    label={defineSourceText("LLM spend (MTD)")}
                    value={formatUsd(totalSpend)}
                    hint={
                      (overQuotaCount ?? 0) > 0
                        ? i18nT(
                            "{count, plural, one {# user over quota} other {# users over quota}}",
                            { count: overQuotaCount },
                          )
                        : usage
                          ? i18nT(
                              "{count, plural, one {# active user} other {# active users}}",
                              { count: usage.users.length },
                            )
                          : undefined
                    }
                    tone={(overQuotaCount ?? 0) > 0 ? "warn" : "neutral"}
                    to="/admin/usage"
                    icon={IconCoin}
                  />
                  <StatTile
                    label={defineSourceText("Failed tasks")}
                    value={formatNumber(failedTaskCount)}
                    hint={
                      scheduled
                        ? defineSourceText("{value0} enabled", {
                            value0: scheduled.tasks.filter((t) => t.enabled)
                              .length,
                          })
                        : undefined
                    }
                    tone={(failedTaskCount ?? 0) > 0 ? "bad" : "ok"}
                    to="/admin/scheduled-tasks"
                    icon={IconClock}
                  />
                  <StatTile
                    label={defineSourceText("Latest audit check")}
                    value={
                      auditChain
                        ? auditChain.status === "verified"
                          ? defineSourceText("verified")
                          : auditChain.status === "truncated"
                            ? defineSourceText("TRUNCATED")
                            : defineSourceText("TAMPERED")
                        : defineSourceText("Not checked")
                    }
                    hint={
                      auditChain
                        ? defineSourceText(
                            "{value0} / {value1} rows · {checkedAt}",
                            {
                              checkedAt: formatDateTime(auditChain.finished_at),
                              value0: formatNumber(auditChain.verified_rows),
                              value1: formatNumber(auditChain.total_rows),
                            },
                          )
                        : undefined
                    }
                    tone={
                      auditChain
                        ? auditChain.status === "verified"
                          ? "ok"
                          : "bad"
                        : "neutral"
                    }
                    to="/admin/audit"
                    icon={IconShieldCheck}
                  />
                  <StatTile
                    label={defineSourceText("Rejected sign-ins")}
                    value={formatNumber(health?.counters.auth_rejections_24h)}
                    hint={defineSourceText("last 24h")}
                    tone={
                      (health?.counters.auth_rejections_24h ?? 0) > 0
                        ? "warn"
                        : "ok"
                    }
                    to="/admin/audit?category=auth_failures"
                    icon={IconFileSearch}
                  />
                </div>
              </section>
            </>
          )}

          {health && (
            <section>
              <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
                {i18nT("Dependencies")}
              </h2>
              <div className="flex flex-wrap gap-2">
                {health.checks.map((check) => (
                  <DependencyPill key={check.name} check={check} />
                ))}
              </div>
            </section>
          )}

          <section>
            <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
              {i18nT("Navigate")}
            </h2>
            <div className="space-y-5">
              {adminNavGroupsFor(access).map((group) => (
                <div key={i18nT(group.title)}>
                  <h3 className="mb-2 text-caption font-semibold uppercase tracking-wider text-muted-foreground/80">
                    {i18nT(group.title)}
                  </h3>
                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                    {group.entries.map((entry) => {
                      const Icon = entry.icon;
                      return (
                        <Link
                          key={entry.path}
                          to={entry.path}
                          className="group flex flex-col gap-1 rounded-md border border-border bg-card p-3 transition-colors hover:bg-surface-hover"
                        >
                          <div className="flex items-center gap-2">
                            <Icon className="h-4 w-4 text-muted-foreground group-hover:text-foreground" />
                            <span className="text-sm font-medium text-foreground">
                              {i18nT(entry.label)}
                            </span>
                            {entry.path === ACCESS_CONTROL_PATH ? (
                              <WaitingCount count={unapproved.total} />
                            ) : null}
                          </div>
                          <p className="text-caption text-muted-foreground">
                            {i18nT(entry.description)}
                          </p>
                        </Link>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
