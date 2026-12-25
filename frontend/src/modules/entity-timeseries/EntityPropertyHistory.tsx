import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";
import { AssetInfoToolSkeleton } from "@/modules/asset-info/AssetInfoLayout";
import { defineSourceText, getActiveLocale, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  formatStamp,
  formatValue,
  granularityForUnit,
  GRANULARITIES,
  type Granularity,
  queryWindow,
  type TimeSeriesPropertySummary,
} from "./entityTimelineUtils";
import type { TimeUnit } from "./timelineScale";

interface TimeSeriesResponse {
  point_count: number;
  truncated: boolean;
  points: Array<{ timestamp: string; value: unknown }>;
}

export function EntityPropertyHistory({
  entityId,
  properties,
  unit,
  windowStart,
  windowEnd,
}: {
  entityId: string;
  properties: TimeSeriesPropertySummary[];
  unit: TimeUnit | null;
  windowStart: number | null;
  windowEnd: number | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [selected, setSelected] = useState(
    () => properties[0]?.property_name ?? "",
  );
  const [override, setOverride] = useState<Granularity | null>(null);
  const granularity = override ?? (unit ? granularityForUnit(unit) : "day");
  const requestKey = `${entityId}:${selected}:${granularity}`;
  const [queryState, setQueryState] = useState<{
    requestKey: string | null;
    series: TimeSeriesResponse | null;
    error: string | null;
  }>({ requestKey: null, series: null, error: null });
  const loading = queryState.requestKey !== requestKey;
  const series = loading ? null : queryState.series;
  const error = loading ? null : queryState.error;

  const active = useMemo(
    () =>
      properties.find((property) => property.property_name === selected) ??
      null,
    [properties, selected],
  );

  useEffect(() => {
    if (!selected) return;
    let current = true;
    const params = new URLSearchParams({
      ...queryWindow(
        granularity,
        windowStart !== null && windowEnd !== null
          ? { startEpochSeconds: windowStart, endEpochSeconds: windowEnd }
          : null,
      ),
      granularity,
      limit: "500",
    });
    apiFetch<TimeSeriesResponse>(
      `/ontology/entities/${entityId}/timeseries/${encodeURIComponent(selected)}?${params}`,
    )
      .then((data) => {
        if (current) setQueryState({ requestKey, series: data, error: null });
      })
      .catch((requestError: unknown) => {
        if (!current) return;
        setQueryState({
          requestKey,
          series: null,
          error:
            requestError instanceof Error
              ? requestError.message
              : defineSourceText("Could not load timeline"),
        });
      });
    return () => {
      current = false;
    };
  }, [entityId, granularity, requestKey, selected, windowStart, windowEnd]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          value={selected}
          onChange={(event) => setSelected(event.target.value)}
          className="h-8 rounded border border-border bg-background px-2 text-sm"
          aria-label={i18nT("Time-series property")}
        >
          {properties.map((property) => (
            <option key={property.property_name} value={property.property_name}>
              {property.property_name.replace(/_/g, " ")}
            </option>
          ))}
        </select>
        <div
          className="flex gap-0.5"
          role="group"
          aria-label={i18nT("Granularity")}
        >
          {GRANULARITIES.map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setOverride(option)}
              aria-pressed={granularity === option}
              className={cn(
                "rounded px-2 py-1 text-caption",
                granularity === option
                  ? "bg-surface-selected font-medium text-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {option}
            </button>
          ))}
        </div>
        {active && active.source_count > 1 ? (
          <span className="ml-auto text-caption text-muted-foreground">
            {i18nRich("merged from {value0} sources", {
              value0: active.source_count,
            })}
          </span>
        ) : null}
      </div>

      {loading ? (
        <AssetInfoToolSkeleton rows={4} />
      ) : error ? (
        <p className="text-xs text-destructive">{error}</p>
      ) : series && series.points.length > 0 ? (
        <div className="space-y-1">
          <ol className="max-h-64 space-y-0.5 overflow-auto">
            {series.points.map((point, index) => (
              <li
                key={`${point.timestamp}-${index}`}
                className="flex items-baseline gap-3 rounded px-2 py-1 text-sm odd:bg-muted/20"
              >
                <span className="w-44 shrink-0 tabular-nums text-muted-foreground">
                  {formatStamp(point.timestamp, granularity)}
                </span>
                <span className="truncate">{formatValue(point.value)}</span>
              </li>
            ))}
          </ol>
          {series.truncated ? (
            <p className="text-caption text-muted-foreground">
              {i18nRich(
                "Showing the first {value0} points; narrow the granularity to see more.",
                {
                  value0: series.point_count.toLocaleString(getActiveLocale()),
                },
              )}
            </p>
          ) : null}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "No observations at this granularity in the window this entity spans.",
          )}
        </p>
      )}
    </div>
  );
}
