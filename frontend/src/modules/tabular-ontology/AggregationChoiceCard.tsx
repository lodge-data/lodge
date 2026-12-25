import { IconCheck, IconLoader2 } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  type AggregationMode,
  type AggregationOptions,
  getAggregationOptions,
} from "./api";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";
import {
  NUMERIC_TIME_SERIES_SHADOWS,
  TIME_SERIES_SHADOWS,
  type TimeSeriesShadow,
} from "./timeSeriesShadows";

interface AggregationChoiceCardProps {
  tableId: string;
  identityColumns: string[];
  availableColumns: string[];
  currentMode: AggregationMode;
  currentRecencyColumn: string | null;
  currentTimeSeriesProperties: TimeSeriesPropertyEntry[];
  onChange: (next: AggregationChoice) => void;
}

export interface TimeSeriesPropertyEntry {
  property: string;
  timestamp_column: string;
  value_column: string;
  value_type: "number" | "string" | "boolean" | "datetime";
  /**
   * How the series is summarized into the single value shown on the entity.
   * The full series is always kept; this only picks the headline number.
   */
  shadow: TimeSeriesShadow;
}

export interface AggregationChoice {
  aggregation: AggregationMode;
  latest_recency_column: string | null;
  time_series_properties: TimeSeriesPropertyEntry[];
}

const VALUE_TYPES: TimeSeriesPropertyEntry["value_type"][] = [
  "number",
  "string",
  "boolean",
  "datetime",
];

const SHADOW_LABELS: Record<TimeSeriesShadow, string> = {
  latest: "Latest value",
  first: "First value",
  mean: "Average",
  sum: "Total",
  min: "Minimum",
  max: "Maximum",
  count: "Count",
};

function formatCount(n: number, fallbackUpperBound: boolean): string {
  if (fallbackUpperBound) {
    return `≤ ${n.toLocaleString(getActiveLocale())}`;
  }
  return n.toLocaleString(getActiveLocale());
}

export function AggregationChoiceCard({
  tableId,
  identityColumns,
  availableColumns,
  currentMode,
  currentRecencyColumn,
  currentTimeSeriesProperties,
  onChange,
}: AggregationChoiceCardProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [options, setOptions] = useState<AggregationOptions | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Stable key for the identity-columns list so we don't refetch when
  // the array reference changes but contents don't.
  const identityKey = useMemo(
    () => identityColumns.join(","),
    [identityColumns],
  );

  useEffect(() => {
    if (!tableId || identityColumns.length === 0) {
      setOptions(null);
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    getAggregationOptions(tableId, identityColumns)
      .then((next) => {
        if (cancelled) return;
        setOptions(next);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load options"),
        );
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // identityKey intentionally tracks the *contents* of identityColumns
    // so passing a fresh array each render doesn't loop the fetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tableId, identityKey]);

  if (identityColumns.length === 0) {
    return (
      <div className="rounded border border-border bg-muted/20 p-3 text-xs text-muted-foreground">
        {i18nT(
          "Pick identity columns first; the choice card needs them to predict entity counts.",
        )}
      </div>
    );
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 rounded border border-border p-3 text-xs text-muted-foreground">
        <IconLoader2 size={14} className="animate-spin" />
        {i18nRich("Computing predicted entity counts…")}
      </div>
    );
  }

  if (error || !options) {
    return (
      <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
        {error || i18nT("Could not load aggregation options.")}
      </div>
    );
  }

  function pick(mode: AggregationMode) {
    if (mode === "row_per_entity") {
      onChange({
        aggregation: "row_per_entity",
        latest_recency_column: null,
        time_series_properties: [],
      });
    } else if (mode === "latest_per_identity") {
      onChange({
        aggregation: "latest_per_identity",
        latest_recency_column: currentRecencyColumn,
        time_series_properties: [],
      });
    } else if (mode === "time_series") {
      onChange({
        aggregation: "time_series",
        latest_recency_column: null,
        time_series_properties: currentTimeSeriesProperties,
      });
    } else {
      onChange({
        aggregation: "aggregate_per_identity",
        latest_recency_column: null,
        time_series_properties: [],
      });
    }
  }

  function updateRecency(column: string) {
    onChange({
      aggregation: "latest_per_identity",
      latest_recency_column: column || null,
      time_series_properties: [],
    });
  }

  function updateTimeSeriesProperties(next: TimeSeriesPropertyEntry[]) {
    onChange({
      aggregation: "time_series",
      latest_recency_column: null,
      time_series_properties: next,
    });
  }

  const distinctUnknown = options.distinct_identity_count === null;

  return (
    <div className="space-y-3">
      <div className="flex items-baseline gap-3 text-xs text-muted-foreground">
        <span>
          {i18nRich("{value0} source rows", {
            value0: options.row_count.toLocaleString(getActiveLocale()),
          })}
        </span>
        {options.connector_display_name && (
          <span>
            {i18nRich("· from {value0}", {
              value0: options.connector_display_name,
            })}
          </span>
        )}
        {distinctUnknown && (
          <span className="text-amber-700">
            {i18nT(
              "· no live snapshot to count distinct identities; dedup counts shown as upper bound",
            )}
          </span>
        )}
      </div>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 xl:grid-cols-4">
        {options.options.map((option) => {
          const selected = option.aggregation === currentMode;
          const recommended = option.aggregation === options.recommended;
          return (
            <button
              key={option.aggregation}
              type="button"
              onClick={() => pick(option.aggregation)}
              className={[
                "flex flex-col gap-2 rounded border p-3 text-left transition",
                selected
                  ? "selection-glass"
                  : "border-border bg-background hover:border-selection-border",
                "cursor-pointer",
              ].join(" ")}
            >
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold">{option.label}</span>
                {recommended && (
                  <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-caption font-semibold text-emerald-800">
                    {i18nT("Recommended")}
                  </span>
                )}
                {selected && (
                  <IconCheck size={14} className="ml-auto text-primary" />
                )}
              </div>
              <div className="text-xs text-muted-foreground">
                {option.description}
              </div>
              <div className="mt-auto space-y-1 text-xs">
                <div>
                  <span className="text-muted-foreground">
                    {i18nT("Predicted:")}
                  </span>
                  <span className="font-mono font-semibold">
                    {formatCount(
                      option.predicted_entity_count,
                      distinctUnknown &&
                        option.aggregation !== "row_per_entity",
                    )}
                  </span>
                  <span className="text-muted-foreground">
                    {" "}
                    {i18nT("entities")}
                  </span>
                </div>
                {option.required_fields.length > 0 && (
                  <div className="text-amber-700">
                    {i18nRich("Requires: {value0}", {
                      value0: option.required_fields.join(", "),
                    })}
                  </div>
                )}
              </div>
            </button>
          );
        })}
      </div>
      <div className="text-xs text-muted-foreground">
        {options.recommended_reason}
      </div>

      {currentMode === "latest_per_identity" && (
        <RecencyColumnPicker
          availableColumns={availableColumns}
          identityColumns={identityColumns}
          value={currentRecencyColumn}
          onChange={updateRecency}
        />
      )}

      {currentMode === "time_series" && (
        <TimeSeriesPropertiesBuilder
          availableColumns={availableColumns}
          identityColumns={identityColumns}
          properties={currentTimeSeriesProperties}
          onChange={updateTimeSeriesProperties}
        />
      )}
    </div>
  );
}

interface RecencyColumnPickerProps {
  availableColumns: string[];
  identityColumns: string[];
  value: string | null;
  onChange: (column: string) => void;
}

function RecencyColumnPicker({
  availableColumns,
  identityColumns,
  value,
  onChange,
}: RecencyColumnPickerProps) {
  const { t: i18nT } = useI18n();
  // The recency column can't also be in identity_columns -- the
  // validator enforces this and will reject the mapping otherwise.
  const eligible = availableColumns.filter(
    (column) => !identityColumns.includes(column),
  );

  return (
    <div className="space-y-1 rounded border border-border bg-muted/10 p-3">
      <label className="text-xs font-semibold">{i18nT("Recency column")}</label>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Column the materializer orders by within each identity bucket. Largest value wins.",
        )}
      </p>
      <select
        className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
        value={value || ""}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{i18nT("— pick a column —")}</option>
        {eligible.map((column) => (
          <option key={column} value={column}>
            {column}
          </option>
        ))}
      </select>
    </div>
  );
}

interface TimeSeriesPropertiesBuilderProps {
  availableColumns: string[];
  identityColumns: string[];
  properties: TimeSeriesPropertyEntry[];
  onChange: (next: TimeSeriesPropertyEntry[]) => void;
}

function TimeSeriesPropertiesBuilder({
  availableColumns,
  identityColumns,
  properties,
  onChange,
}: TimeSeriesPropertiesBuilderProps) {
  const { t: i18nT } = useI18n();
  // TS columns can't overlap with identity_columns -- identity defines
  // the bucket, the TS columns are within it. The validator rejects
  // overlap; mirror the constraint here so the UI doesn't let
  // operators pick something that'll fail at approve time.
  const eligible = availableColumns.filter(
    (column) => !identityColumns.includes(column),
  );

  function addRow() {
    onChange([
      ...properties,
      {
        property: "",
        timestamp_column: "",
        value_column: "",
        value_type: "number",
        shadow: "latest",
      },
    ]);
  }

  function updateRow(index: number, patch: Partial<TimeSeriesPropertyEntry>) {
    const next = properties.map((entry, i) =>
      i === index ? { ...entry, ...patch } : entry,
    );
    onChange(next);
  }

  function removeRow(index: number) {
    onChange(properties.filter((_, i) => i !== index));
  }

  return (
    <div className="space-y-2 rounded border border-border bg-muted/10 p-3">
      <div className="flex items-center gap-2">
        <label className="text-xs font-semibold">
          {i18nT("Time-series properties")}
        </label>
        <Button
          variant="outline"
          size="sm"
          onClick={addRow}
          className="ml-auto h-7 text-xs"
        >
          {i18nT("Add property")}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Each entry creates one queryable time-series property on every materialized entity, pointing back at this DataTable.",
        )}
      </p>
      {properties.length === 0 ? (
        <div className="rounded border border-dashed border-border bg-background px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "No time-series properties yet. Add at least one — the materializer will reject this mapping otherwise.",
          )}
        </div>
      ) : (
        <div className="space-y-2">
          {properties.map((entry, index) => (
            <div
              key={index}
              /* Two labelled columns, not five squeezed cells: inside this
                 narrow modal a 5-across grid truncated every field to
                 "proper"/"snaps"/"value"/"numb". */
              className="space-y-2 rounded border border-border bg-background p-3"
            >
              <div className="flex items-start gap-2">
                <div className="grid flex-1 grid-cols-1 gap-2 sm:grid-cols-2">
                  <label className="flex flex-col gap-1">
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Property name")}
                    </span>
                    <input
                      type="text"
                      placeholder={i18nT("e.g. position")}
                      value={entry.property}
                      onChange={(event) =>
                        updateRow(index, { property: event.target.value })
                      }
                      className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Time column (the axis)")}
                    </span>
                    <select
                      value={entry.timestamp_column}
                      onChange={(event) =>
                        updateRow(index, {
                          timestamp_column: event.target.value,
                        })
                      }
                      className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
                    >
                      <option value="">{i18nT("Select a column…")}</option>
                      {eligible.map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Value column (what varies)")}
                    </span>
                    <select
                      value={entry.value_column}
                      onChange={(event) =>
                        updateRow(index, { value_column: event.target.value })
                      }
                      className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
                    >
                      <option value="">{i18nT("Select a column…")}</option>
                      {eligible.map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Value type")}
                    </span>
                    <select
                      value={entry.value_type}
                      onChange={(event) => {
                        const valueType = event.target
                          .value as TimeSeriesPropertyEntry["value_type"];
                        updateRow(index, {
                          value_type: valueType,
                          // A text series cannot be averaged; fall back to the
                          // newest value rather than leaving an invalid pair.
                          shadow:
                            valueType !== "number" &&
                            NUMERIC_TIME_SERIES_SHADOWS.includes(entry.shadow)
                              ? "latest"
                              : entry.shadow,
                        });
                      }}
                      className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
                    >
                      {VALUE_TYPES.map((type) => (
                        <option key={type} value={type}>
                          {type}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Summary on entity")}
                    </span>
                    <select
                      value={entry.shadow}
                      onChange={(event) =>
                        updateRow(index, {
                          shadow: event.target.value as TimeSeriesShadow,
                        })
                      }
                      className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
                      title={i18nT(
                        "The one value shown on the entity; every observation stays in the series.",
                      )}
                    >
                      {TIME_SERIES_SHADOWS.map((shadow) => (
                        <option
                          key={shadow}
                          value={shadow}
                          disabled={
                            entry.value_type !== "number" &&
                            NUMERIC_TIME_SERIES_SHADOWS.includes(shadow)
                          }
                        >
                          {SHADOW_LABELS[shadow]}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => removeRow(index)}
                  className="mt-5 h-8 shrink-0 text-xs text-destructive hover:text-destructive"
                >
                  {i18nT("Remove")}
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
