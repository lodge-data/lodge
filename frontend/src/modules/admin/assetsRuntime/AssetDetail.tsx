import {
  IconChevronDown,
  IconChevronRight,
  IconLoader2,
  IconPlayerPlay,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { AdminAssetBackfillLauncher } from "../AdminAssetBackfillLauncher";
import { CopyableCode, StructuredJsonViewer } from "../adminUxControls";
import {
  formatAssetKey,
  formatPartitionLabel,
  getAssetRuntimeProfile,
  humanizeIdentifier,
} from "./formatters";
import type {
  AssetRow,
  MaterializationPolicy,
  MaterializationsResponse,
  MaterializeResponse,
  PartitionKeysResponse,
  PartitionShape,
} from "./types";
import { MaterializationPolicyEditor } from "./MaterializationPolicyEditor";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function AssetCard({
  asset,
  isExpanded,
  onToggle,
}: {
  asset: AssetRow;
  isExpanded: boolean;
  onToggle: () => void;
}) {
  const { t: i18nT } = useI18n();
  const profile = getAssetRuntimeProfile(asset.key);
  return (
    <div
      className="border-border overflow-hidden rounded border"
      data-testid={`asset-row-${asset.key}`}
    >
      <button
        onClick={onToggle}
        className="hover:bg-surface-hover flex w-full items-center justify-between px-3 py-2 text-left"
      >
        <div className="min-w-0 flex items-center gap-2">
          {isExpanded ? (
            <IconChevronDown className="text-muted-foreground h-3 w-3" />
          ) : (
            <IconChevronRight className="text-muted-foreground h-3 w-3" />
          )}
          <div className="min-w-0">
            <div className="text-foreground truncate text-sm font-medium">
              {profile.name}
            </div>
            <div className="text-muted-foreground truncate text-caption">
              {profile.purpose}
            </div>
          </div>
          {asset.group && (
            <span className="bg-muted text-muted-foreground rounded px-1.5 py-0.5 text-caption">
              {humanizeIdentifier(asset.group)}
            </span>
          )}
          <PartitionBadge partitions={asset.partitions} />
        </div>
        <div className="text-muted-foreground shrink-0 text-caption">
          {asset.deps.length > 0
            ? i18nT(
                "{count, plural, one {# prerequisite} other {# prerequisites}}",
                { count: asset.deps.length },
              )
            : i18nT("Can run independently")}
        </div>
      </button>
      {isExpanded && <AssetDetail asset={asset} />}
    </div>
  );
}

function RunStatusBadge({
  succeeded,
  failed,
  skipped,
}: {
  succeeded: number;
  failed: number;
  skipped: number;
}) {
  const { t: i18nT } = useI18n();
  /** Inline summary of a finished run. ``succeeded`` is the
   *  per-asset count (always >=1 on a clean run because the target
   *  asset itself counts), so a green "ok" is the common shape. */
  if (failed > 0) {
    return (
      <span
        className="bg-rose-500/10 text-rose-400 rounded px-1 py-0.5 text-caption"
        title={i18nT("{value0} failed", { value0: failed })}
      >
        {i18nT("failed")}
      </span>
    );
  }
  if (skipped > 0) {
    return (
      <span
        className="bg-amber-500/10 text-amber-400 rounded px-1 py-0.5 text-caption"
        title={i18nT("{value0} skipped (upstream failed)", { value0: skipped })}
      >
        {i18nT("skipped")}
      </span>
    );
  }
  return (
    <span
      className="bg-emerald-500/10 text-emerald-400 rounded px-1 py-0.5 text-caption"
      title={i18nT("{value0} succeeded", { value0: succeeded })}
    >
      {i18nT("ok")}
    </span>
  );
}

function PartitionBadge({ partitions }: { partitions: PartitionShape }) {
  const { t: i18nT } = useI18n();
  if (partitions.kind === "none") {
    return (
      <span className="bg-zinc-500/10 text-zinc-400 rounded px-1.5 py-0.5 text-caption">
        {i18nT("whole system")}
      </span>
    );
  }
  const scopeName =
    partitions.name === null
      ? "items"
      : humanizeIdentifier(partitions.name.replace(/s$/, ""));
  return (
    <span
      className={`rounded px-1.5 py-0.5 text-caption ${
        partitions.kind === "dynamic"
          ? "bg-emerald-500/10 text-emerald-400"
          : "bg-amber-500/10 text-amber-400"
      }`}
    >
      {partitions.kind === "dynamic" ? i18nT("per") : i18nT("fixed")}{" "}
      {scopeName}
    </span>
  );
}

function AssetDetail({ asset }: { asset: AssetRow }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { systemAdmin } = useAdminCan();
  const profile = getAssetRuntimeProfile(asset.key);
  const [partitions, setPartitions] = useState<PartitionKeysResponse | null>(
    null,
  );
  const [materializations, setMaterializations] =
    useState<MaterializationsResponse | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  /** Set of partition keys currently being materialized. Per-key
   *  in-flight gate: the trigger button is disabled while THAT
   *  specific key is in flight, but distinct keys can dispatch
   *  concurrently (the runner is per-call). A single-string
   *  ``runningPartition`` slot would race when the user clicks B
   *  before A finishes — the second click's setState would clobber
   *  the first's loading indicator, and the first's ``finally``
   *  would clear the second's gate prematurely. Set semantics
   *  delivers the per-key semantics the docstring promised. */
  const [runningPartitions, setRunningPartitions] = useState<Set<string>>(
    () => new Set(),
  );
  /** Result of the most recent dispatch, keyed by partition key.
   *  ``""`` is used as the key for unpartitioned assets so the same
   *  state holds both shapes without a separate slot. */
  const [runResults, setRunResults] = useState<
    Record<string, MaterializeResponse>
  >({});
  /** Per-key error slot. A single shared slot would let an error
   *  on key B clobber a successful error display on key A. */
  const [runErrors, setRunErrors] = useState<Record<string, string>>({});
  const [policy, setPolicy] = useState<MaterializationPolicy>(asset.policy);

  useEffect(() => {
    setPolicy(asset.policy);
  }, [asset.policy]);

  const loadDetail = useCallback(() => {
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    Promise.all([
      apiFetch<PartitionKeysResponse>(
        `/admin/assets/${encodeURIComponent(asset.key)}/partitions`,
      ),
      apiFetch<MaterializationsResponse>(
        `/admin/assets/${encodeURIComponent(asset.key)}/materializations?limit=20`,
      ),
    ])
      .then(([p, m]) => {
        if (cancelled) return;
        setPartitions(p);
        setMaterializations(m);
      })
      .catch((err) => {
        if (cancelled) return;
        setDetailError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load detail"),
        );
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [asset.key]);

  useEffect(() => loadDetail(), [loadDetail]);

  const triggerMaterialize = useCallback(
    async (partitionKey: string | null) => {
      const stateKey = partitionKey ?? "";
      // Block re-entry on the same key only — different keys can
      // dispatch concurrently. Functional setState reads the
      // CURRENT set, so the guard isn't fooled by a stale closure
      // when the user clicks B mid-flight while A is still
      // running.
      let alreadyRunning = false;
      setRunningPartitions((prev) => {
        if (prev.has(stateKey)) {
          alreadyRunning = true;
          return prev;
        }
        const next = new Set(prev);
        next.add(stateKey);
        return next;
      });
      if (alreadyRunning) return;
      setRunErrors((prev) => {
        if (!(stateKey in prev)) return prev;
        const next = { ...prev };
        delete next[stateKey];
        return next;
      });
      try {
        const res = await apiFetch<MaterializeResponse>(
          `/admin/assets/${encodeURIComponent(asset.key)}/materialize`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ partition_key: partitionKey }),
          },
        );
        setRunResults((prev) => ({ ...prev, [stateKey]: res }));
        // Refresh materializations after a successful (or failed —
        // either way the stream has new state worth showing) run.
        try {
          const fresh = await apiFetch<MaterializationsResponse>(
            `/admin/assets/${encodeURIComponent(asset.key)}/materializations?limit=20`,
          );
          setMaterializations(fresh);
        } catch {
          // Don't clobber the run result on a refresh failure.
        }
      } catch (err) {
        const msg =
          err instanceof Error ? err.message : "Materialization failed";
        setRunErrors((prev) => ({ ...prev, [stateKey]: msg }));
      } finally {
        setRunningPartitions((prev) => {
          if (!prev.has(stateKey)) return prev;
          const next = new Set(prev);
          next.delete(stateKey);
          return next;
        });
      }
    },
    [asset.key],
  );

  const refreshMaterializations = useCallback(async () => {
    const fresh = await apiFetch<MaterializationsResponse>(
      `/admin/assets/${encodeURIComponent(asset.key)}/materializations?limit=20`,
    );
    setMaterializations(fresh);
  }, [asset.key]);

  return (
    <div
      className="border-border bg-muted/20 space-y-3 border-t px-3 py-3"
      data-testid={`asset-detail-${asset.key}`}
    >
      <div className="border-border bg-background rounded border px-2 py-2">
        <div className="text-muted-foreground text-caption font-medium uppercase tracking-wide">
          {i18nT("What this job maintains")}
        </div>
        <div className="text-foreground mt-1 text-xs">{profile.purpose}</div>
        <div className="text-muted-foreground mt-1 text-caption">
          {profile.scope}
        </div>
        {asset.description && asset.description !== profile.purpose && (
          <details className="text-muted-foreground mt-2 text-caption">
            <summary className="cursor-pointer">
              {i18nT("Developer description")}
            </summary>
            <p className="mt-1">{asset.description}</p>
          </details>
        )}
        <details className="text-muted-foreground mt-2 text-caption">
          <summary className="cursor-pointer">
            {i18nT("Technical asset key")}
          </summary>
          <div className="mt-1 font-mono text-caption">{asset.key}</div>
        </details>
      </div>

      {asset.deps.length > 0 && (
        <div>
          <div className="text-muted-foreground mb-1 text-caption font-medium uppercase tracking-wide">
            {i18nT("Runs after")}
          </div>
          <div className="flex flex-wrap gap-1">
            {asset.deps.map((d) => (
              <span
                key={d}
                className="border-border bg-background rounded border px-1.5 py-0.5 text-caption"
              >
                {formatAssetKey(d)}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* The policy row is deployment-global per asset key
          (PATCH /admin/assets/{key}/policy is require_system_admin). */}
      {systemAdmin && (
        <details className="border-border bg-background rounded border px-2 py-2">
          <summary className="text-foreground cursor-pointer text-xs font-medium">
            {i18nT("Pipeline settings")}
          </summary>
          <div className="mt-2">
            <MaterializationPolicyEditor
              assetKey={asset.key}
              policy={policy}
              onPolicyChange={setPolicy}
            />
          </div>
        </details>
      )}

      <details className="border-border bg-background rounded border px-2 py-2">
        <summary className="text-foreground cursor-pointer text-xs font-medium">
          {i18nT("Rebuild historical outputs")}
        </summary>
        <div className="mt-2">
          <AdminAssetBackfillLauncher
            asset={asset}
            onBackfillExecuted={refreshMaterializations}
          />
        </div>
      </details>

      {detailError && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive rounded border px-2 py-1 text-caption">
          {detailError}
        </div>
      )}

      {detailLoading && !partitions && !materializations && (
        <div className="text-muted-foreground flex items-center gap-2 text-caption">
          <IconLoader2 className="h-3 w-3 animate-spin" />
          {i18nRich("Loading detail…")}
        </div>
      )}

      {partitions && (
        <div>
          <div className="text-muted-foreground mb-1 text-caption font-medium uppercase tracking-wide">
            {i18nT("Work items {value0}", { value0: " " })}{" "}
            {partitions.dimension && (
              <span className="text-muted-foreground/70 normal-case">
                ({humanizeIdentifier(partitions.dimension)})
              </span>
            )}
          </div>
          {partitions.partition_kind !== "dynamic" ? (
            <p className="text-muted-foreground text-caption italic">
              {partitions.partition_kind === "none"
                ? i18nT("This job runs as one whole-system task.")
                : i18nT("This job has a fixed list of work items.")}
            </p>
          ) : partitions.keys.length === 0 ? (
            <p className="text-muted-foreground text-caption italic">
              {i18nT(
                "No work items have been registered yet. They appear as matching documents, tables, or mappings are created.",
              )}
            </p>
          ) : (
            <div
              className="max-h-48 overflow-y-auto"
              data-testid={`asset-partitions-${asset.key}`}
            >
              <ul className="space-y-1">
                {partitions.keys.map((k) => {
                  const result = runResults[k];
                  const isRunning = runningPartitions.has(k);
                  const err = runErrors[k];
                  return (
                    <li key={k} className="flex flex-col gap-0.5 text-caption">
                      <div className="flex items-center gap-2">
                        <span className="text-muted-foreground flex-1 truncate font-mono">
                          {formatPartitionLabel(k)}
                        </span>
                        {result && (
                          <RunStatusBadge
                            succeeded={result.succeeded}
                            failed={result.failed}
                            skipped={result.skipped}
                          />
                        )}
                        <button
                          onClick={() => triggerMaterialize(k)}
                          disabled={isRunning}
                          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
                          data-testid={`asset-materialize-${asset.key}-${k}`}
                        >
                          {isRunning ? (
                            <IconLoader2 size={10} className="animate-spin" />
                          ) : (
                            <IconPlayerPlay size={10} />
                          )}{" "}
                          {i18nRich("Run now")}
                        </button>
                      </div>
                      {err && (
                        <div className="border-destructive/30 bg-destructive/10 text-destructive ml-4 rounded border px-2 py-0.5 text-caption">
                          {err}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
              {partitions.truncated && (
                <p className="text-muted-foreground/70 mt-1 text-caption italic">
                  {i18nRich(
                    "Showing {value0} of {value1} — result truncated server-side.",
                    {
                      value0: partitions.keys.length,
                      value1: partitions.total_count,
                    },
                  )}
                </p>
              )}
            </div>
          )}
        </div>
      )}

      {materializations && (
        <div>
          <div className="text-muted-foreground mb-1 text-caption font-medium uppercase tracking-wide">
            {i18nT("Recent runs")}
          </div>
          {materializations.rows.length === 0 ? (
            <p className="text-muted-foreground text-caption italic">
              {i18nT("This job has not recorded a completed run yet.")}
            </p>
          ) : (
            <div
              className="space-y-1"
              data-testid={`asset-materializations-${asset.key}`}
            >
              {materializations.rows.map((row) => (
                <div
                  key={row.id}
                  className="border-border bg-background rounded border px-2 py-1 text-caption"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-muted-foreground font-mono text-caption">
                      <CopyableCode value={row.asset_id} /> ·{" "}
                      {new Date(row.emitted_at).toLocaleString(
                        getActiveLocale(),
                      )}
                    </span>
                  </div>
                  {row.metadata_json && (
                    <div className="mt-1">
                      <StructuredJsonViewer value={row.metadata_json} />
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
