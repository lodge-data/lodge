import {
  IconAlertTriangle,
  IconLoader2,
  IconPlayerPlay,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import {
  formatAssetDisplay,
  groupStaleMaterializations,
  humanizeIdentifier,
  shortId,
} from "./formatters";
import type {
  MaterializeResponse,
  StaleMaterializationRow,
  StaleMaterializationsResponse,
} from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function StaleMaterializationDiagnostics() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [data, setData] = useState<StaleMaterializationsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [repairing, setRepairing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiFetch<StaleMaterializationsResponse>(
        "/admin/assets/stale-materializations?limit=10",
      );
      setData(response);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load stale materialization diagnostics"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function repair(row: StaleMaterializationRow) {
    if (!row.repair_asset_key || !row.repair_partition_key) return;
    const key = `${row.asset_kind}:${row.asset_id}`;
    setRepairing(key);
    setError(null);
    try {
      await apiFetch<MaterializeResponse>(
        `/admin/assets/stale-materializations/repair?asset_kind=${encodeURIComponent(
          row.asset_kind,
        )}&asset_id=${encodeURIComponent(row.asset_id)}`,
        {
          method: "POST",
          body: JSON.stringify({ partition_key: row.repair_partition_key }),
        },
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Repair failed"));
    } finally {
      setRepairing(null);
    }
  }

  const groupedRows = groupStaleMaterializations(data?.rows ?? []);
  return (
    <div className="border-border mb-3 rounded border p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <IconAlertTriangle className="h-4 w-4 text-amber-400" />
          <div>
            <div className="text-foreground text-xs font-semibold">
              {i18nT("Outdated computed outputs")}
            </div>
            <div className="text-muted-foreground text-caption">
              {i18nT(
                "Results that were computed before one of their inputs changed.",
              )}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
          data-testid="stale-materializations-refresh"
        >
          <IconRefresh size={10} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive mb-2 rounded border px-2 py-1 text-caption">
          {error}
        </div>
      )}
      {loading && !data ? (
        <div className="text-muted-foreground flex items-center gap-2 text-caption">
          <IconLoader2 className="h-3 w-3 animate-spin" />
          {i18nRich("Loading diagnostics…")}
        </div>
      ) : groupedRows.length === 0 ? (
        <div className="text-muted-foreground text-caption">
          {i18nT("Everything computed by the asset graph is current.")}
        </div>
      ) : (
        <div className="space-y-1" data-testid="stale-materializations-list">
          {groupedRows.map(({ row, count }) => {
            const key = `${row.asset_kind}:${row.asset_id}`;
            const canRepair = row.repair_asset_key && row.repair_partition_key;
            return (
              <div
                key={`${key}:${row.upstream_kind}:${row.upstream_id}`}
                className="border-border flex flex-wrap items-start justify-between gap-2 rounded border px-2 py-1.5"
              >
                <div className="min-w-0 flex-1">
                  <div className="text-foreground truncate text-xs font-medium">
                    {formatAssetDisplay(row.asset_name, row.asset_kind)}
                    {count > 1 && (
                      <span className="text-muted-foreground ml-1 font-normal">
                        {i18nRich("( {value0} matching records)", {
                          value0: count,
                        })}
                      </span>
                    )}
                  </div>
                  <div className="text-muted-foreground text-caption">
                    {i18nRich(
                      "Needs recompute because {value0} {value1} changed after it was last built.",
                      {
                        value0: formatAssetDisplay(
                          row.upstream_name,
                          row.upstream_kind,
                        ),
                        value1:
                          count > 1
                            ? i18nT(
                                " and {count, plural, one {# other input} other {# other inputs}}",
                                { count: count - 1 },
                              )
                            : "",
                      },
                    )}
                  </div>
                  <details className="text-muted-foreground mt-1 text-caption">
                    <summary className="cursor-pointer">
                      {i18nT("Technical identifiers")}
                    </summary>
                    <div className="mt-1 grid gap-0.5 font-mono text-caption">
                      <span>
                        {i18nRich("Output: {value0} / {value1}", {
                          value0: row.asset_kind,
                          value1: shortId(row.asset_id),
                        })}
                      </span>
                      <span>
                        {i18nRich("Input: {value0} / {value1}", {
                          value0: row.upstream_kind,
                          value1: shortId(row.upstream_id),
                        })}
                      </span>
                      <span>
                        {i18nRich("Edge: {value0}", {
                          value0: humanizeIdentifier(row.edge_type),
                        })}
                      </span>
                    </div>
                  </details>
                </div>
                <button
                  type="button"
                  onClick={() => repair(row)}
                  disabled={!canRepair || repairing === key}
                  className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
                  data-testid={`stale-materialization-repair-${row.asset_id}`}
                >
                  {repairing === key ? (
                    <IconLoader2 size={10} className="animate-spin" />
                  ) : (
                    <IconPlayerPlay size={10} />
                  )}
                  {canRepair ? i18nT("Repair") : i18nT("Manual review")}
                </button>
              </div>
            );
          })}
          {data?.truncated && (
            <div className="text-muted-foreground text-caption">
              {i18nRich("Showing the first {value0} affected outputs.", {
                value0: groupedRows.length,
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
