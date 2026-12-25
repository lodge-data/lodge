import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError, apiFetch } from "@/api/client";
import { useI18n } from "@/lib/i18n";
import { toast } from "sonner";

export interface HealthCheck {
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

interface UserUsageRow {
  user_id: string | null;
  user_email: string | null;
  call_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
}

interface UsageSummaryResponse {
  month_start_iso: string;
  max_monthly_cost_usd_per_user: number;
  users: UserUsageRow[];
}

interface ScheduledTaskRow {
  task_name: string;
  enabled: boolean;
  last_status: string | null;
  next_run_at: string | null;
  last_run_at: string | null;
}

interface ScheduledTaskListResponse {
  tasks: ScheduledTaskRow[];
}

interface AuditChainVerifyResponse {
  status: string;
  finished_at: string;
  total_rows: number;
  verified_rows: number;
  first_tamper_id: string | null;
  first_tamper_reason: string | null;
}

export function useAdminDashboardMetrics(
  isSystemAdmin: boolean,
  auditEntitled: boolean,
) {
  const { t } = useI18n();
  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [usage, setUsage] = useState<UsageSummaryResponse | null>(null);
  const [scheduled, setScheduled] = useState<ScheduledTaskListResponse | null>(
    null,
  );
  const [auditChain, setAuditChain] = useState<AuditChainVerifyResponse | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [systemPanelsForbidden, setSystemPanelsForbidden] = useState(false);
  const generation = useRef(0);

  const load = useCallback(async () => {
    const requestGeneration = ++generation.current;
    setErrors([]);
    setSystemPanelsForbidden(!isSystemAdmin);
    if (!isSystemAdmin) {
      setHealth(null);
      setUsage(null);
      setScheduled(null);
      setAuditChain(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    const current = () => generation.current === requestGeneration;
    const receive = async <T>(
      name: string,
      request: Promise<T>,
      update: (value: T) => void,
    ) => {
      try {
        const value = await request;
        if (current()) update(value);
      } catch (cause) {
        if (!current()) return;
        if (cause instanceof ApiRequestError && cause.status === 403) {
          setSystemPanelsForbidden(true);
        } else {
          setErrors((failures) => [...failures, `${name}: ${cause}`]);
        }
      }
    };
    if (!auditEntitled) setAuditChain(null);
    await Promise.all([
      receive(
        "health",
        apiFetch<SystemHealthResponse>("/admin/system/health"),
        setHealth,
      ),
      receive(
        "usage",
        apiFetch<UsageSummaryResponse>("/admin/usage"),
        setUsage,
      ),
      receive(
        "scheduled",
        apiFetch<ScheduledTaskListResponse>("/admin/scheduled-tasks"),
        setScheduled,
      ),
      ...(auditEntitled
        ? [
            receive(
              "audit",
              apiFetch<{ verifications: AuditChainVerifyResponse[] }>(
                "/admin/audit-chain/verifications?limit=1",
              ),
              (response) => setAuditChain(response.verifications[0] ?? null),
            ),
          ]
        : []),
    ]);
    if (current()) setLoading(false);
  }, [isSystemAdmin, auditEntitled]);

  useEffect(() => {
    void load();
    return () => {
      generation.current += 1;
    };
  }, [load]);

  useEffect(() => {
    if (!isSystemAdmin || systemPanelsForbidden) return;
    let cancelled = false;
    let polling = false;
    const tick = async () => {
      if (polling) return;
      polling = true;
      const requestGeneration = generation.current;
      const refresh = async <T>(
        request: Promise<T>,
        update: (value: T) => void,
        message: string,
        id: string,
      ) => {
        try {
          const value = await request;
          if (!cancelled && generation.current === requestGeneration)
            update(value);
        } catch (cause) {
          if (cancelled || generation.current !== requestGeneration) return;
          console.error(message, cause);
          toast.error(t(message), { id });
        }
      };
      await Promise.all([
        refresh(
          apiFetch<SystemHealthResponse>("/admin/system/health"),
          setHealth,
          "Failed to refresh system health",
          "admin-system-health-refresh",
        ),
        refresh(
          apiFetch<ScheduledTaskListResponse>("/admin/scheduled-tasks"),
          setScheduled,
          "Failed to refresh scheduled tasks",
          "admin-scheduled-tasks-refresh",
        ),
      ]);
      polling = false;
    };
    const interval = setInterval(() => void tick(), 30000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [isSystemAdmin, systemPanelsForbidden, t]);

  return {
    health,
    usage,
    scheduled,
    auditChain,
    loading,
    errors,
    systemPanelsForbidden,
    load,
  };
}
