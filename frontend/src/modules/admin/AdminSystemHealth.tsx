import {
  IconActivity,
  IconAlertTriangle,
  IconCheck,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import { formatUptime } from "@/lib/format";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface HealthCheck {
  name: string;
  ok: boolean;
  detail?: string | null;
}

interface SystemHealthResponse {
  app_name: string;
  uptime_seconds: number;
  debug: boolean;
  log_format: string;
  sentry_enabled: boolean;
  metrics_enabled: boolean;
  checks: HealthCheck[];
  counters: Record<string, number>;
}

function Card({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
  tone?: "neutral" | "ok" | "warn" | "bad";
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-semibold text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {children}
      </div>
    </div>
  );
}

export function AdminSystemHealth() {
  const { t: i18nT } = useI18n();
  const [data, setData] = useState<SystemHealthResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiFetch<SystemHealthResponse>("/admin/system/health");
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const interval = setInterval(load, 30000);
    return () => clearInterval(interval);
  }, [load]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconActivity className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("System Health")}
          </h1>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
        >
          <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
          {i18nT("Refresh")}
        </button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-4">
        {!data ? (
          <div className="text-center text-sm text-muted-foreground">
            {i18nT("Loading...")}
          </div>
        ) : (
          <div className="space-y-6">
            <section>
              <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
                {i18nT("Process")}
              </h2>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <Card label={defineSourceText("App")}>{data.app_name}</Card>
                <Card label={defineSourceText("Uptime")}>{formatUptime(data.uptime_seconds)}</Card>
                <Card label={defineSourceText("Debug")} tone={data.debug ? "warn" : "neutral"}>
                  {data.debug ? i18nT("ON") : i18nT("OFF")}
                </Card>
                <Card label={defineSourceText("Log Format")}>{data.log_format}</Card>
              </div>
            </section>

            <section>
              <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
                {i18nT("Dependencies")}
              </h2>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                {data.checks.map((check) => (
                  <Card
                    key={check.name}
                    label={check.name}
                    tone={check.ok ? "ok" : "bad"}
                  >
                    <span className="flex items-center gap-1">
                      {check.ok ? (
                        <IconCheck className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                      ) : (
                        <IconX className="h-4 w-4 text-destructive" />
                      )}
                      {check.ok ? i18nT("OK") : check.detail || i18nT("Failed")}
                    </span>
                  </Card>
                ))}
                <Card
                  label={defineSourceText("Sentry")}
                  tone={data.sentry_enabled ? "ok" : "neutral"}
                >
                  {data.sentry_enabled ? i18nT("Enabled") : i18nT("Disabled")}
                </Card>
                <Card
                  label="/metrics"
                  tone={data.metrics_enabled ? "ok" : "neutral"}
                >
                  {data.metrics_enabled ? i18nT("Enabled") : i18nT("Disabled")}
                </Card>
              </div>
            </section>

            <section>
              <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
                {i18nT("Counters")}
              </h2>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                {Object.entries(data.counters).map(([key, value]) => (
                  <Card key={key} label={key.replace(/_/g, " ")}>
                    {value.toLocaleString(getActiveLocale())}
                  </Card>
                ))}
              </div>
            </section>

            {data.debug && (
              <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
                <IconAlertTriangle className="h-4 w-4 shrink-0" />
                <span>
                  {i18nT(
                    "Debug mode is ON. Don't run with this enabled in production — it exposes verbose error messages and disables some safeguards.",
                  )}
                </span>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
