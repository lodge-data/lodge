import { useState } from "react";

import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { useI18n } from "@/lib/i18n";
import type { EntityTimeSeriesSnapshotValue } from "@/modules/network-analysis/useEntityTimeSeriesSnapshot";

import {
  formatValue,
  humanizeProperty,
  type TimeSeriesPropertySummary,
} from "./entityTimelineUtils";
import {
  epochSecondsOf,
  observedLabelAtUnit,
  type TimeUnit,
} from "./timelineScale";
import { TimelineObservationEditor } from "./TimelineObservationEditor";

const COLUMNS =
  "grid-cols-[minmax(6rem,1fr)_minmax(7rem,1.4fr)_minmax(6.5rem,auto)_2rem]";

export interface EntityValuesAtProps {
  entityId: string;
  projectId: string | null;
  properties: TimeSeriesPropertySummary[];
  values: EntityTimeSeriesSnapshotValue[] | null;
  epochSeconds: number;
  unit: TimeUnit;
  loading: boolean;
  onSaved: () => void | Promise<void>;
}

/**
 * What each property was at the selected instant -- and only then.
 *
 * The surface this replaces listed every historical value at once, which asked
 * the reader to do the joining: scan a column of dates, decide which row was
 * current, repeat per property. A profile answers that instead of posing it.
 */
export function EntityValuesAt({
  entityId,
  projectId,
  properties,
  values,
  epochSeconds,
  unit,
  loading,
  onSaved,
}: EntityValuesAtProps) {
  const { t: i18nT } = useI18n();
  // Rows the reader opened to see a whole value. URLs routinely exceed the
  // column, and a truncation with no affordance makes them un-copyable.
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const byProperty = new Map(
    values?.map((value) => [value.property_name, value]) ?? [],
  );
  const recorded = values?.filter((value) => value.observed_at !== null).length;

  return (
    <section
      aria-label={i18nT("Values at the selected time")}
      className="min-w-0 overflow-hidden rounded-md border border-border bg-background"
    >
      <header className="flex h-8 items-center justify-between gap-2 border-b border-border bg-muted/30 px-3">
        <h3 className="truncate text-caption font-semibold text-muted-foreground">
          {i18nT("Values")}
        </h3>
        <span className="shrink-0 text-caption tabular-nums text-muted-foreground">
          {loading || recorded === undefined
            ? i18nT("{value0} properties", { value0: properties.length })
            : i18nT("{value0} of {value1} known", {
                value0: recorded,
                value1: properties.length,
              })}
        </span>
      </header>
      <div
        className={`grid ${COLUMNS} gap-2 border-b border-border px-3 py-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground`}
      >
        <span>{i18nT("Property")}</span>
        <span>{i18nT("Value")}</span>
        <span>{i18nT("Recorded")}</span>
        <span className="sr-only">{i18nT("Actions")}</span>
      </div>
      <div
        className="max-h-72 overflow-y-auto"
        onWheel={handoffWheelAtBoundary}
      >
        {properties.map((property) => {
          const value = byProperty.get(property.property_name);
          const observedAt = epochSecondsOf(value?.observed_at ?? null);
          const isOpen = expanded.has(property.property_name);
          return (
            <div
              key={property.property_name}
              className={`grid ${COLUMNS} min-h-9 items-center gap-2 border-b border-border/70 px-3 py-1 text-xs last:border-b-0 odd:bg-muted/10`}
            >
              <span className="truncate font-medium">
                {humanizeProperty(property.property_name)}
              </span>
              {loading ? (
                <span className="h-4 w-24 animate-pulse rounded bg-muted" />
              ) : (
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() =>
                    setExpanded((previous) => {
                      const next = new Set(previous);
                      if (next.has(property.property_name)) {
                        next.delete(property.property_name);
                      } else {
                        next.add(property.property_name);
                      }
                      return next;
                    })
                  }
                  className={
                    isOpen
                      ? "min-w-0 select-text whitespace-normal break-all text-left"
                      : "min-w-0 cursor-pointer truncate text-left"
                  }
                >
                  {formatValue(value?.value)}
                </button>
              )}
              {loading ? (
                <span className="h-4 w-14 animate-pulse rounded bg-muted" />
              ) : (
                <span className="whitespace-nowrap tabular-nums text-muted-foreground">
                  {observedAt === null
                    ? i18nT("Never")
                    : observedLabelAtUnit(observedAt, epochSeconds, unit)}
                </span>
              )}
              {projectId ? (
                <TimelineObservationEditor
                  entityId={entityId}
                  projectId={projectId}
                  propertyName={property.property_name}
                  valueType={value?.value_type ?? property.value_type}
                  currentValue={value?.value}
                  effectiveEpochSeconds={epochSeconds}
                  onSaved={onSaved}
                />
              ) : (
                <span />
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
