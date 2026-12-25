import { useCallback, useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";
import { useAdminTenants } from "@/hooks/useAdminTenants";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TenantConfigEntry {
  key: string;
  is_secret: boolean;
  overridden: boolean;
  value: unknown;
}

interface TenantConfigView {
  entries: TenantConfigEntry[];
  llm_budget_usd: number | null;
  effective_llm_budget_usd: number;
}

function displayValue(entry: TenantConfigEntry): string {
  if (entry.value === null || entry.value === undefined) return "";
  return String(entry.value);
}

/**
 * Per-tenant configuration overrides.
 *
 * A tenant admin edits their OWN tenant (self-service endpoints). A system
 * admin picks any tenant and edits it (cross-tenant endpoints) — the
 * "override everything" surface. Secret values (BYO provider keys) are
 * write-only: shown as configured/not, never read back.
 */
export function AdminTenantConfig() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const isSystemAdmin = useIsSystemAdmin();
  const { tenants } = useAdminTenants(isSystemAdmin);
  // Reading takes tenant.settings.read (the page's rule); every write here
  // takes tenant.settings.write, or the system-admin cross-tenant routes.
  const { can, administrator } = useAdminCan();
  const canWrite = isSystemAdmin || can("tenant.settings.write");
  // Provider keys and endpoints decide where the tenant's model traffic goes,
  // so the backend keeps them administrator-only.
  const canWriteKey = (key: string) =>
    canWrite && (!key.startsWith("provider_") || administrator);
  const [selectedTenant, setSelectedTenant] = useState<string>("");

  const base = useMemo<string | null>(() => {
    if (isSystemAdmin) {
      return selectedTenant ? `/admin/tenants/${selectedTenant}/config` : null;
    }
    return "/admin/tenant-config";
  }, [isSystemAdmin, selectedTenant]);

  const [view, setView] = useState<TenantConfigView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [budgetDraft, setBudgetDraft] = useState<string>("");

  const apply = useCallback((v: TenantConfigView) => {
    setView(v);
    setBudgetDraft(v.llm_budget_usd == null ? "" : String(v.llm_budget_usd));
    setDrafts({});
    setError(null);
  }, []);

  const load = useCallback(() => {
    if (!base) {
      setView(null);
      return;
    }
    apiFetch<TenantConfigView>(base)
      .then(apply)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [base, apply]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- tenant scope changes must reset or fetch the scope-bound configuration.
    load();
  }, [load]);

  const setOverride = async (key: string, value: string) => {
    if (!base) return;
    try {
      const v = await apiFetch<TenantConfigView>(
        `${base}/${encodeURIComponent(key)}`,
        { method: "PUT", body: JSON.stringify({ value }) },
      );
      apply(v);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const clearOverride = async (key: string) => {
    if (!base) return;
    try {
      const v = await apiFetch<TenantConfigView>(
        `${base}/${encodeURIComponent(key)}`,
        { method: "DELETE" },
      );
      apply(v);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const saveBudget = async () => {
    if (!base) return;
    const trimmed = budgetDraft.trim();
    const llm_budget_usd = trimmed === "" ? null : Number(trimmed);
    if (
      llm_budget_usd !== null &&
      (Number.isNaN(llm_budget_usd) || llm_budget_usd < 0)
    ) {
      setError(
        defineSourceText(
          "Budget must be a non-negative number, or blank for the default.",
        ),
      );
      return;
    }
    try {
      const v = await apiFetch<TenantConfigView>(`${base}/llm-budget`, {
        method: "PUT",
        body: JSON.stringify({ llm_budget_usd }),
      });
      apply(v);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="p-6 space-y-6">
      <div>
        <h1 className="text-xl font-semibold">
          {i18nT("Tenant configuration")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {i18nT(
            "Per-tenant overrides for model choice, extraction throughput, LLM budget, and bring-your-own provider keys. Unset values inherit the deployment default.",
          )}
        </p>
      </div>

      {isSystemAdmin ? (
        <div className="flex items-center gap-2">
          <label className="text-sm font-medium" htmlFor="tenant-select">
            {i18nT("Tenant")}
          </label>
          <select
            id="tenant-select"
            className="border rounded px-2 py-1 text-sm"
            value={selectedTenant}
            onChange={(e) => setSelectedTenant(e.target.value)}
          >
            <option value="">{i18nT("Select a tenant…")}</option>
            {tenants.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      {error ? (
        <div className="text-sm text-red-600" role="alert">
          {error}
        </div>
      ) : null}

      {view ? (
        <>
          <section className="space-y-2">
            <h2 className="text-sm font-semibold">
              {i18nT("Monthly LLM budget (USD)")}
            </h2>
            <div className="flex items-center gap-2">
              <input
                className="border rounded px-2 py-1 text-sm w-40"
                placeholder={i18nT("deployment default")}
                value={budgetDraft}
                readOnly={!canWrite}
                onChange={(e) => setBudgetDraft(e.target.value)}
              />
              {canWrite && (
                <button
                  className="border rounded px-3 py-1 text-sm"
                  onClick={saveBudget}
                  type="button"
                >
                  {i18nT("Save")}
                </button>
              )}
              <span className="text-xs text-muted-foreground">
                {i18nRich("Effective: {value0}", {
                  value0:
                    view.effective_llm_budget_usd === 0
                      ? i18nT("uncapped")
                      : `$${view.effective_llm_budget_usd}`,
                })}
              </span>
            </div>
          </section>

          <section className="space-y-2">
            <h2 className="text-sm font-semibold">{i18nT("Settings")}</h2>
            <table className="w-full text-sm border-collapse">
              <thead>
                <tr className="text-left border-b">
                  <th className="py-1 pr-4">{i18nT("Key")}</th>
                  <th className="py-1 pr-4">{i18nT("Value")}</th>
                  {canWrite && <th className="py-1">{i18nT("Actions")}</th>}
                </tr>
              </thead>
              <tbody>
                {view.entries.map((entry) => {
                  const draft = drafts[entry.key];
                  const current = draft ?? displayValue(entry);
                  return (
                    <tr key={entry.key} className="border-b">
                      <td className="py-1 pr-4 align-top">
                        <span className="font-mono">{entry.key}</span>
                        {entry.is_secret ? (
                          <span className="ml-2 text-xs text-muted-foreground">
                            {i18nT("secret")}
                          </span>
                        ) : null}
                        {entry.overridden ? (
                          <span className="ml-2 text-xs text-blue-600">
                            {i18nT("overridden")}
                          </span>
                        ) : null}
                      </td>
                      <td className="py-1 pr-4 align-top">
                        <input
                          className="border rounded px-2 py-1 text-sm w-64"
                          type={entry.is_secret ? "password" : "text"}
                          placeholder={
                            entry.is_secret
                              ? entry.overridden
                                ? i18nT("configured (hidden)")
                                : i18nT("not set")
                              : i18nT("inherits default")
                          }
                          value={entry.is_secret ? (draft ?? "") : current}
                          readOnly={!canWriteKey(entry.key)}
                          onChange={(e) =>
                            setDrafts((d) => ({
                              ...d,
                              [entry.key]: e.target.value,
                            }))
                          }
                        />
                      </td>
                      {canWrite && (
                        <td className="py-1 align-top space-x-2">
                          {canWriteKey(entry.key) && (
                            <>
                              <button
                                className="border rounded px-2 py-1 text-xs"
                                type="button"
                                onClick={() => setOverride(entry.key, current)}
                              >
                                {i18nT("Set")}
                              </button>
                              <button
                                className="border rounded px-2 py-1 text-xs disabled:opacity-40"
                                type="button"
                                disabled={!entry.overridden}
                                onClick={() => clearOverride(entry.key)}
                              >
                                {i18nT("Clear")}
                              </button>
                            </>
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
        </>
      ) : isSystemAdmin ? (
        <p className="text-sm text-muted-foreground">
          {i18nT("Select a tenant to view and edit its configuration.")}
        </p>
      ) : null}
    </div>
  );
}

export default AdminTenantConfig;
