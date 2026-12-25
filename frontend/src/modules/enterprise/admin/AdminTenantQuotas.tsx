import {
  IconGauge,
  IconLoader2,
  IconPlus,
  IconTrash,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

interface TenantQuotaRead {
  id: string;
  tenant_id: string;
  metric: string;
  limit_value: number;
  period: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

interface TenantQuotaStatusRead {
  quota: TenantQuotaRead;
  used: number;
  exceeded: boolean;
  remaining: number;
}

interface Tenant {
  id: string;
  name: string;
  slug: string;
}

const METRICS = [
  "storage_bytes",
  "database_bytes",
  "llm_tokens_input",
  "llm_tokens_output",
  "api_calls",
];
const PERIODS = ["monthly", "daily", "hourly", "total"];

function usageBar(used: number, limit: number): number {
  if (limit <= 0) return 0;
  return Math.min(100, Math.round((used / limit) * 100));
}

export function AdminTenantQuotas() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [searchParams] = useSearchParams();
  // Quotas are set by an operator. A tenant caller reads their own tenant's
  // limits through GET /admin/tenant-quotas/self and sees no write controls.
  const systemAdmin = useIsSystemAdmin();
  const [statuses, setStatuses] = useState<TenantQuotaStatusRead[]>([]);
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);

  const [tenantId, setTenantId] = useState("");
  const [metric, setMetric] = useState(METRICS[0]);
  const [period, setPeriod] = useState(PERIODS[0]);
  const [limitValue, setLimitValue] = useState("1000");

  function resetForm() {
    setTenantId(tenants[0]?.id ?? "");
    setMetric(METRICS[0]);
    setPeriod(PERIODS[0]);
    setLimitValue("1000");
  }

  async function load() {
    setLoading(true);
    setError(null);
    try {
      if (!systemAdmin) {
        setStatuses(
          await apiFetch<TenantQuotaStatusRead[]>("/admin/tenant-quotas/self"),
        );
        return;
      }
      const [quotasData, tenantsData] = await Promise.all([
        apiFetch<TenantQuotaStatusRead[]>("/admin/tenant-quotas"),
        apiFetch<Tenant[]>("/admin/tenants"),
      ]);
      setStatuses(quotasData);
      setTenants(tenantsData);
      if (!tenantId && tenantsData[0]) {
        const requestedTenantId = searchParams.get("tenant_id");
        const requestedTenant = requestedTenantId
          ? tenantsData.find((tenant) => tenant.id === requestedTenantId)
          : null;
        setTenantId(requestedTenant?.id ?? tenantsData[0].id);
      }
    } catch (e: unknown) {
      setError(
        e instanceof Error ? e.message : defineSourceText("Failed to load"),
      );
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [systemAdmin]); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      await apiFetch("/admin/tenant-quotas", {
        method: "POST",
        body: JSON.stringify({
          tenant_id: tenantId,
          metric,
          period,
          limit_value: parseInt(limitValue, 10),
          enabled: true,
        }),
      });
      toast.success(i18nT("Quota created"));
      setCreateOpen(false);
      resetForm();
      load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Create failed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(status: TenantQuotaStatusRead) {
    const tenant = tenants.find((t) => t.id === status.quota.tenant_id);
    const ok = await confirm({
      title: i18nT("Delete quota"),
      description: defineText("Delete {value0}/{value1} quota for {value2}?", {
        value0: status.quota.metric,
        value1: status.quota.period,
        value2: tenant?.name ?? status.quota.tenant_id,
      }),
      confirmLabel: i18nT("Delete"),
    });
    if (!ok) return;
    setDeleting(status.quota.id);
    try {
      await apiFetch(`/admin/tenant-quotas/${status.quota.id}`, {
        method: "DELETE",
      });
      setStatuses((prev) => prev.filter((s) => s.quota.id !== status.quota.id));
      toast.success(i18nT("Quota deleted"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Delete failed"));
    } finally {
      setDeleting(null);
    }
  }

  return (
    <div className="flex flex-col gap-6 p-6">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <IconGauge size={20} aria-hidden />
          <h1 className="text-2xl font-semibold">{i18nT("Tenant Quotas")}</h1>
        </div>
        {systemAdmin && (
          <Button
            onClick={() => setCreateOpen(true)}
            disabled={tenants.length === 0}
          >
            <IconPlus size={16} className="mr-1" aria-hidden />
            {i18nRich("New quota")}
          </Button>
        )}
      </div>

      <p className="text-sm text-muted-foreground">
        {i18nT(
          "Per-tenant per-metric caps. When a tenant exceeds a quota, gated endpoints return 429. Live usage is read from the metering event stream on every page load.",
        )}
      </p>

      {loading && <p className="text-muted-foreground">{i18nT("Loading…")}</p>}
      {error && <p className="text-destructive">{error}</p>}

      {!loading && statuses.length === 0 && (
        <div className="rounded border border-dashed p-8 text-center text-sm text-muted-foreground">
          {systemAdmin
            ? i18nT(
                "No quotas configured. Create one to enforce per-tenant resource limits.",
              )
            : i18nT("No quotas are configured for your tenant.")}
        </div>
      )}

      {statuses.length > 0 && (
        <div className="flex flex-col gap-3">
          {statuses.map((s) => {
            const tenant = tenants.find((t) => t.id === s.quota.tenant_id);
            const pct = usageBar(s.used, s.quota.limit_value);
            return (
              <div
                key={s.quota.id}
                className="flex items-start justify-between gap-4 rounded border bg-card p-4"
              >
                <div className="flex flex-col gap-1.5 min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    {systemAdmin && (
                      <span className="font-medium">
                        {tenant?.name ?? s.quota.tenant_id}
                      </span>
                    )}
                    <span className="rounded bg-secondary px-1.5 py-0.5 text-caption font-medium">
                      {s.quota.metric}
                    </span>
                    <span className="rounded bg-secondary px-1.5 py-0.5 text-caption text-muted-foreground">
                      {s.quota.period}
                    </span>
                    {s.exceeded && (
                      <span className="rounded bg-destructive/15 px-1.5 py-0.5 text-caption font-medium text-destructive">
                        {i18nT("exceeded")}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <div className="h-1.5 flex-1 rounded bg-muted overflow-hidden">
                      <div
                        className={[
                          "h-full rounded transition-all",
                          s.exceeded
                            ? "bg-destructive"
                            : pct > 80
                              ? "bg-amber-500"
                              : "bg-emerald-500",
                        ].join(" ")}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <span className="text-xs text-muted-foreground shrink-0">
                      {s.used.toLocaleString(getActiveLocale())} /{" "}
                      {s.quota.limit_value.toLocaleString(getActiveLocale())}
                    </span>
                  </div>
                </div>
                {systemAdmin && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="text-destructive hover:bg-destructive/10 shrink-0"
                    onClick={() => handleDelete(s)}
                    disabled={deleting === s.quota.id}
                  >
                    {deleting === s.quota.id ? (
                      <IconLoader2
                        size={14}
                        className="animate-spin"
                        aria-hidden
                      />
                    ) : (
                      <IconTrash size={14} aria-hidden />
                    )}
                  </Button>
                )}
              </div>
            );
          })}
        </div>
      )}

      {systemAdmin && (
        <Dialog
          open={createOpen}
          onOpenChange={(o) => {
            setCreateOpen(o);
            if (!o) resetForm();
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{i18nT("New quota")}</DialogTitle>
            </DialogHeader>
            <form
              id="create-quota-form"
              onSubmit={handleCreate}
              className="flex flex-col gap-3"
            >
              <div className="flex flex-col gap-1">
                <label className="text-xs font-medium" htmlFor="q-tenant">
                  {i18nT("Tenant")}
                </label>
                <select
                  id="q-tenant"
                  value={tenantId}
                  onChange={(e) => setTenantId(e.target.value)}
                  className="rounded border bg-background px-2 py-1.5 text-sm"
                >
                  {tenants.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} ({t.slug})
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium" htmlFor="q-metric">
                    {i18nT("Metric")}
                  </label>
                  <select
                    id="q-metric"
                    value={metric}
                    onChange={(e) => setMetric(e.target.value)}
                    className="rounded border bg-background px-2 py-1.5 text-sm"
                  >
                    {METRICS.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium" htmlFor="q-period">
                    {i18nT("Period")}
                  </label>
                  <select
                    id="q-period"
                    value={period}
                    onChange={(e) => setPeriod(e.target.value)}
                    className="rounded border bg-background px-2 py-1.5 text-sm"
                  >
                    {PERIODS.map((p) => (
                      <option key={p} value={p}>
                        {p}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-xs font-medium" htmlFor="q-limit">
                  {i18nT("Limit value")}
                </label>
                <Input
                  id="q-limit"
                  type="number"
                  min={1}
                  value={limitValue}
                  onChange={(e) => setLimitValue(e.target.value)}
                  required
                />
              </div>
            </form>
            <DialogFooter>
              <DialogClose asChild>
                <Button variant="outline">{i18nT("Cancel")}</Button>
              </DialogClose>
              <Button
                type="submit"
                form="create-quota-form"
                disabled={saving || !tenantId}
              >
                {saving && (
                  <IconLoader2
                    size={14}
                    className="mr-1 animate-spin"
                    aria-hidden
                  />
                )}{" "}
                {i18nRich("Create")}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
