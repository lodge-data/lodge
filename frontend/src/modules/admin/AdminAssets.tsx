import {
  IconCircuitDiode,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { apiFetch } from "@/api/client";
import { Separator } from "@/components/ui/separator";
import { PendingEmbeddingBackfillPanel } from "./AdminPendingEmbeddingBackfill";
import { AssetCard } from "./assetsRuntime/AssetDetail";
import { AssetGraphExecutionQueue } from "./assetsRuntime/AssetGraphExecutionQueue";
import { AssetGraphOpsDashboard } from "./assetsRuntime/AssetGraphOpsDashboard";
import { StaleMaterializationDiagnostics } from "./assetsRuntime/StaleMaterializationDiagnostics";
import type { AssetListResponse, AssetRow } from "./assetsRuntime/types";
import { defineSourceText, useI18n } from "@/lib/i18n";

type RuntimeTab = "overview" | "stale" | "queue" | "computes";

/** /admin/assets — registry inspector for the asset pipeline.
 *
 * Lists every registered @asset, lets the admin expand one to see
 * its dependencies, partition keys, and recent materializations.
 * Admin operators can trigger one-off materializations and edit the
 * persisted auto-materialization policy for each asset key. */
export function AdminAssets() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [assets, setAssets] = useState<AssetRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<RuntimeTab>("overview");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<AssetListResponse>("/admin/assets");
      setAssets(data.assets);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load assets"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconCircuitDiode className="text-muted-foreground h-5 w-5" />
          <div>
            <h1 className="text-foreground text-lg font-semibold">
              {i18nT("Asset Graph Runtime")}
            </h1>
            <p className="text-muted-foreground text-xs">
              {i18nT("Compute assets, stale outputs, and queued repair work.")}
            </p>
          </div>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-2 py-1 text-xs disabled:opacity-50"
          data-testid="assets-refresh"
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

      <div className="border-border flex items-center gap-1 border-b bg-muted/20 px-3 py-2 text-xs">
        <RuntimeTabButton
          active={activeTab === "overview"}
          onClick={() => setActiveTab("overview")}
        >
          {i18nT("Overview")}
        </RuntimeTabButton>
        <RuntimeTabButton
          active={activeTab === "stale"}
          onClick={() => setActiveTab("stale")}
        >
          {i18nT("Stale outputs")}
        </RuntimeTabButton>
        <RuntimeTabButton
          active={activeTab === "queue"}
          onClick={() => setActiveTab("queue")}
        >
          {i18nT("Queue")}
        </RuntimeTabButton>
        <RuntimeTabButton
          active={activeTab === "computes"}
          onClick={() => setActiveTab("computes")}
        >
          {i18nT("Compute assets")}
        </RuntimeTabButton>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {activeTab === "overview" && (
          <>
            <AssetGraphOpsDashboard />
            <PendingEmbeddingBackfillPanel />
          </>
        )}
        {activeTab === "stale" && <StaleMaterializationDiagnostics />}
        {activeTab === "queue" && <AssetGraphExecutionQueue />}
        {activeTab === "computes" && (
          <>
            {loading && assets.length === 0 ? (
              <div className="text-muted-foreground flex items-center justify-center gap-2 p-8 text-sm">
                <IconLoader2 className="h-4 w-4 animate-spin" />
                {i18nRich("Loading…")}
              </div>
            ) : assets.length === 0 ? (
              <div className="border-border text-muted-foreground rounded border border-dashed p-8 text-center text-sm">
                {i18nRich(
                  "No @assets registered. Check that the worker + api processes both import <tag0>{value0}</tag0> at startup.",
                  {
                    value0: i18nT("backend.modules.asset_graph.assets"),
                    tag0: (chunks) => <code>{chunks}</code>,
                  },
                )}
              </div>
            ) : (
              <div className="space-y-2" data-testid="assets-list">
                {assets.map((asset) => (
                  <AssetCard
                    key={asset.key}
                    asset={asset}
                    isExpanded={expanded === asset.key}
                    onToggle={() =>
                      setExpanded(expanded === asset.key ? null : asset.key)
                    }
                  />
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function RuntimeTabButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded px-2.5 py-1 font-medium transition-colors ${
        active
          ? "bg-background text-foreground shadow-sm"
          : "text-muted-foreground hover:bg-background/70 hover:text-foreground"
      }`}
    >
      {children}
    </button>
  );
}
