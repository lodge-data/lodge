import { useMemo, useState } from "react";

import type { Citation } from "@/modules/lineage/api";
import { useEntityTimeSeriesSnapshot } from "@/modules/network-analysis/useEntityTimeSeriesSnapshot";
import { useI18n } from "@/lib/i18n";

import { AnnotatedTimeline } from "./AnnotatedTimeline";
import { EntityPropertyHistory } from "./EntityPropertyHistory";
import { EntityRelationshipsAt } from "./EntityRelationshipsAt";
import { EntityValuesAt } from "./EntityValuesAt";
import {
  snapshotValueRange,
  timelineBounds,
  useEntityTimeline,
} from "./entityTimelineApi";
import type { TimeSeriesPropertySummary } from "./entityTimelineUtils";
import { timelineMediaMarkers } from "./timelineMedia";
import { timelineScale } from "./timelineScale";

export interface EntityTimelineProps {
  entityId: string;
  projectId: string | null;
  properties: TimeSeriesPropertySummary[];
  /** The entity's citations, used to place attached media on the timeline. */
  citations?: Citation[] | null;
  onChanged?: () => void | Promise<void>;
}

/**
 * An entity as it stood at one instant, with an annotated timeline to move it.
 *
 * Three panels, one question. The timeline says what happened and when; the
 * value and connection panels answer what was true at the instant the reader
 * chose. Nothing on this surface lists history as a flat dump, because reading
 * a history is the work the page is supposed to have already done.
 */
export function EntityTimeline({
  entityId,
  projectId,
  properties,
  citations,
  onChanged,
}: EntityTimelineProps) {
  const { t: i18nT } = useI18n();
  const [selection, setSelection] = useState<{
    entityId: string;
    epochSeconds: number;
  } | null>(null);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const selected =
    selection?.entityId === entityId ? selection.epochSeconds : null;
  // Read the clock once, at mount. Calling Date.now() during render makes the
  // render impure, and because the probe instant is part of the snapshot fetch
  // key, a fresh value on every render would refetch in a loop.
  const [mountedAtEpochSeconds] = useState(() =>
    Math.floor(Date.now() / 1_000),
  );

  const media = useMemo(
    () => timelineMediaMarkers(citations, projectId),
    [citations, projectId],
  );
  const {
    timeline,
    loading: timelineLoading,
    error: timelineError,
  } = useEntityTimeline(entityId, projectId);

  // Probing "now" asks for the latest observation at or before this instant,
  // which is what an unmoved playhead should show. The observed range comes
  // back with it, computed over the whole series rather than cut off at as_of,
  // so it calibrates the axis without depending on the probe.
  const probeEpochSeconds = selected ?? mountedAtEpochSeconds;
  const {
    snapshot,
    rangeSnapshot,
    loading: valuesLoading,
    error: valuesError,
  } = useEntityTimeSeriesSnapshot(
    entityId,
    projectId,
    probeEpochSeconds,
    refreshRevision,
  );

  const valueRange = snapshotValueRange(rangeSnapshot, mountedAtEpochSeconds);
  const bounds = useMemo(
    () =>
      timelineBounds(
        timeline,
        [
          valueRange?.startEpochSeconds ?? null,
          valueRange?.endEpochSeconds ?? null,
          ...media.markers.map((marker) => marker.epochSeconds),
        ],
        mountedAtEpochSeconds,
      ),
    [
      media.markers,
      mountedAtEpochSeconds,
      timeline,
      valueRange?.startEpochSeconds,
      valueRange?.endEpochSeconds,
    ],
  );

  const effective =
    selected ??
    (bounds
      ? Math.min(
          Math.max(mountedAtEpochSeconds, bounds.startEpochSeconds),
          bounds.endEpochSeconds,
        )
      : mountedAtEpochSeconds);
  const unit = bounds
    ? timelineScale(bounds.startEpochSeconds, bounds.endEpochSeconds).unit
    : "day";
  const error = timelineError ?? valuesError;

  return (
    <div data-testid="entity-timeline" className="space-y-2">
      {bounds ? (
        <AnnotatedTimeline
          timeline={timeline}
          bounds={bounds}
          selectedEpochSeconds={effective}
          onSelect={(epochSeconds) => setSelection({ entityId, epochSeconds })}
          onClearSelection={() => setSelection(null)}
          hasSelection={selected !== null}
          media={media.markers}
          projectId={projectId}
          loading={timelineLoading}
        />
      ) : (
        <p className="rounded-md border border-border bg-background px-3 py-3 text-xs text-muted-foreground">
          {timelineLoading || valuesLoading
            ? i18nT("Building this entity’s timeline…")
            : i18nT("Nothing about this entity carries a date yet.")}
        </p>
      )}

      {media.undatedCount > 0 ? (
        <p className="px-1 text-caption text-muted-foreground">
          {i18nT(
            "{value0} attached files carry no capture time, so they are not placed on the timeline.",
            { value0: media.undatedCount },
          )}
        </p>
      ) : null}

      {error ? (
        <p className="rounded border border-destructive/30 bg-destructive/5 px-2 py-1.5 text-xs text-destructive">
          {i18nT(error)}
        </p>
      ) : null}

      <div className="grid min-w-0 gap-2 [grid-template-columns:repeat(auto-fit,minmax(min(100%,26rem),1fr))]">
        {properties.length > 0 ? (
          <EntityValuesAt
            entityId={entityId}
            projectId={projectId}
            properties={properties}
            values={snapshot?.values ?? null}
            epochSeconds={effective}
            unit={unit}
            loading={valuesLoading}
            onSaved={async () => {
              setRefreshRevision((current) => current + 1);
              await onChanged?.();
            }}
          />
        ) : null}
        <EntityRelationshipsAt
          timeline={timeline}
          projectId={projectId}
          epochSeconds={effective}
          unit={unit}
          loading={timelineLoading}
        />
      </div>

      {properties.length > 0 && bounds ? (
        <details className="rounded-md border border-border bg-background">
          <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground">
            {i18nT("Inspect one property’s full history")}
          </summary>
          <div className="border-t border-border p-3">
            <EntityPropertyHistory
              entityId={entityId}
              properties={properties}
              unit={unit}
              windowStart={bounds.startEpochSeconds}
              windowEnd={bounds.endEpochSeconds}
            />
          </div>
        </details>
      ) : null}
    </div>
  );
}
