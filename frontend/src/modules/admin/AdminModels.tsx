import { toast } from "sonner";
import {
  IconBoxModel,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { LLMModel, ModelCatalogSyncStatus } from "@/api/types";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";
import { AddModelModal } from "./AdminModelAddDialog";
import { ModelCatalogSyncLine } from "./AdminModelCatalogSync";
import { isActiveTaskStatus } from "./scheduledTaskStatus";
import { PROVIDER_OPTIONS } from "./providerOptions";


function priceLabel(price: number | null): string {
  if (price === null || price === undefined) return "—";
  if (price === 0) return "$0";
  return `$${price.toFixed(2)}`;
}

function sourceBadge(source: LLMModel["source"]) {
  const styles: Record<LLMModel["source"], string> = {
    builtin: "bg-muted text-muted-foreground",
    fetched: "bg-blue-500/10 text-blue-500",
    manual: "bg-violet-500/10 text-violet-500",
  };
  return (
    <span
      className={`rounded px-1.5 py-0.5 text-[9px] uppercase tracking-wide ${styles[source]}`}
    >
      {source}
    </span>
  );
}

export function AdminModels() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [models, setModels] = useState<LLMModel[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncStatus, setSyncStatus] = useState<ModelCatalogSyncStatus | null>(
    null,
  );
  const [queueing, setQueueing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [filterAvailable, setFilterAvailable] = useState(false);
  const [filterProvider, setFilterProvider] = useState<string>("all");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [data, status] = await Promise.all([
        apiFetch<LLMModel[]>("/admin/models"),
        apiFetch<ModelCatalogSyncStatus>("/admin/models/sync"),
      ]);
      setModels(data);
      setSyncStatus(status);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load models"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const syncActive = isActiveTaskStatus(syncStatus?.task.last_status);

  // While a sync runs on the worker, follow it and reload the models when it ends.
  useEffect(() => {
    if (!syncActive) return;
    const timer = window.setInterval(async () => {
      try {
        const status = await apiFetch<ModelCatalogSyncStatus>(
          "/admin/models/sync",
        );
        if (isActiveTaskStatus(status.task.last_status)) {
          setSyncStatus(status);
        } else {
          await load();
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : defineSourceText("Failed to load models"));
      }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [syncActive, load]);

  const syncNow = async () => {
    if (!syncStatus) return;
    setQueueing(true);
    try {
      await apiFetch(
        `/admin/scheduled-tasks/${encodeURIComponent(syncStatus.task.task_name)}/run`,
        { method: "POST" },
      );
      setSyncStatus(
        await apiFetch<ModelCatalogSyncStatus>("/admin/models/sync"),
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Sync failed to start"));
    } finally {
      setQueueing(false);
    }
  };

  const handleDelete = async (model: LLMModel) => {
    if (
      !(await confirm({
        title: defineText("Delete {value0}?", { value0: model.display_name }),
        description: i18nT("Built-in/fetched rows reappear on next sync."),
      }))
    )
      return;
    try {
      await apiFetch(`/admin/models/${model.id}`, { method: "DELETE" });
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Delete failed"));
    }
  };

  const visible = models.filter((m) => {
    if (filterAvailable && !m.available) return false;
    if (filterProvider !== "all" && m.provider !== filterProvider) return false;
    return true;
  });

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconBoxModel className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Models")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={load}
            disabled={loading}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
            {i18nT("Reload")}
          </button>
          <button
            onClick={syncNow}
            disabled={!syncStatus || !syncStatus.task.enabled || syncActive || queueing}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            <IconRefresh
              size={12}
              className={syncActive || queueing ? "animate-spin" : ""}
            />
            {i18nT("Sync catalog")}
          </button>
          <button
            onClick={() => setShowAdd(true)}
            className="flex items-center gap-1 rounded border border-border bg-primary px-2 py-1 text-xs text-primary-foreground hover:opacity-90"
          >
            <IconPlus size={12} />
            {i18nT("Add custom")}
          </button>
        </div>
      </div>
      <Separator />
      <ModelCatalogSyncLine status={syncStatus} />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex items-center gap-3 border-b border-border bg-muted/20 px-3 py-2 text-xs">
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={filterAvailable}
            onChange={(e) => setFilterAvailable(e.target.checked)}
          />
          {i18nRich("Available only")}
        </label>
        <label className="flex items-center gap-1.5">
          {i18nRich("Provider")}
          <select
            value={filterProvider}
            onChange={(e) => setFilterProvider(e.target.value)}
            className="rounded border border-border bg-background px-2 py-0.5 text-xs"
          >
            <option value="all">{i18nT("All")}</option>
            {PROVIDER_OPTIONS.map((p) => (
              <option key={p.value} value={p.value}>
                {i18nT(p.label)}
              </option>
            ))}
          </select>
        </label>
        <span className="ml-auto text-muted-foreground">
          {i18nRich("{value0} of {value1} models", {
            value0: visible.length,
            value1: models.length,
          })}
        </span>
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {visible.length === 0 ? (
          <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
            {loading
              ? i18nT("Loading...")
              : i18nT("No models match the current filter")}
          </div>
        ) : (
          <div className="overflow-hidden rounded border border-border">
            <table className="w-full text-xs">
              <thead className="bg-muted/30">
                <tr>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Provider")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Model")}
                  </th>
                  <th className="px-3 py-2 text-right font-semibold text-muted-foreground">
                    {i18nT("Context")}
                  </th>
                  <th className="px-3 py-2 text-right font-semibold text-muted-foreground">
                    {i18nT("Input $/1M")}
                  </th>
                  <th className="px-3 py-2 text-right font-semibold text-muted-foreground">
                    {i18nT("Output $/1M")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Capabilities")}
                  </th>
                  <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                    {i18nT("Source")}
                  </th>
                  <th className="w-12 px-3 py-2"></th>
                </tr>
              </thead>
              <tbody>
                {visible.map((m) => (
                  <tr
                    key={m.id}
                    className="border-t border-border hover:bg-surface-hover"
                  >
                    <td className="px-3 py-2 font-medium text-foreground">
                      {m.provider}
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-foreground">
                          {m.model_id}
                        </span>
                        {m.retired_at ? (
                          <span className="rounded bg-muted px-1 py-0.5 text-[9px] uppercase text-muted-foreground">
                            {i18nT("no longer offered")}
                          </span>
                        ) : m.available ? (
                          <span className="rounded bg-emerald-500/10 px-1 py-0.5 text-[9px] uppercase text-emerald-500">
                            {i18nT("available")}
                          </span>
                        ) : (
                          <span className="rounded bg-muted px-1 py-0.5 text-[9px] uppercase text-muted-foreground">
                            {i18nT("unavailable")}
                          </span>
                        )}
                        {m.pricing_needed && !m.retired_at && (
                          <span className="rounded bg-amber-500/10 px-1 py-0.5 text-[9px] uppercase text-amber-600">
                            {i18nT("pricing needed")}
                          </span>
                        )}
                      </div>
                      <div className="text-caption text-muted-foreground">
                        {m.display_name}
                      </div>
                    </td>
                    <td className="px-3 py-2 text-right text-muted-foreground">
                      {m.context_window?.toLocaleString(getActiveLocale()) ??
                        "—"}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-foreground">
                      {priceLabel(m.input_price_per_1m)}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-foreground">
                      {priceLabel(m.output_price_per_1m)}
                    </td>
                    <td className="px-3 py-2 text-caption text-muted-foreground">
                      {m.supports_tools && i18nT("tools")}
                      {m.supports_embedding &&
                        (m.embedding_dimensions
                          ? i18nT("embedding {dimensions}d", {
                              dimensions: m.embedding_dimensions,
                            })
                          : i18nT("embedding"))}
                    </td>
                    <td className="px-3 py-2">{sourceBadge(m.source)}</td>
                    <td className="px-3 py-2 text-right">
                      <button
                        onClick={() => handleDelete(m)}
                        className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-destructive"
                        title={i18nT("Delete")}
                      >
                        <IconTrash size={12} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {showAdd && (
        <AddModelModal
          onClose={() => setShowAdd(false)}
          onSaved={() => {
            setShowAdd(false);
            load();
          }}
        />
      )}
    </div>
  );
}
