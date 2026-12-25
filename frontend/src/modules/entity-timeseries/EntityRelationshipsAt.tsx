import { useMemo } from "react";
import { Link } from "react-router-dom";

import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { useI18n, getActiveLocale } from "@/lib/i18n";

import { annotationsActiveAt, type PlacedTimeline } from "./entityTimelineApi";
import { formatAtUnit, type TimeUnit } from "./timelineScale";
import type { PlacedAnnotation } from "./timelineViewport";

export interface EntityRelationshipsAtProps {
  timeline: PlacedTimeline;
  projectId: string | null;
  epochSeconds: number;
  unit: TimeUnit;
  loading: boolean;
}

/**
 * The connections that held at the selected instant.
 *
 * Resolved from the timeline already on the page rather than from a request per
 * instant. The valid-time bounds that decide the answer arrived with the
 * annotations, so scrubbing costs nothing and the panel keeps up with the
 * playhead instead of trailing it by a round trip.
 */
export function EntityRelationshipsAt({
  timeline,
  projectId,
  epochSeconds,
  unit,
  loading,
}: EntityRelationshipsAtProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const when = formatAtUnit(epochSeconds, unit);
  const active = useMemo(
    () => annotationsActiveAt(timeline, epochSeconds),
    [timeline, epochSeconds],
  );

  return (
    <section
      aria-label={i18nT("Connections at {value0}", { value0: when })}
      className="min-w-0 overflow-hidden rounded-md border border-border bg-background"
    >
      <header className="flex h-8 items-center justify-between gap-2 border-b border-border bg-muted/30 px-3">
        <h3 className="truncate text-caption font-semibold text-muted-foreground">
          {i18nRich("Connections at {value0}", { value0: when })}
        </h3>
        <span className="shrink-0 text-caption tabular-nums text-muted-foreground">
          {loading
            ? i18nT("Loading")
            : active.length.toLocaleString(getActiveLocale())}
        </span>
      </header>
      {loading ? (
        <RelationshipSkeleton />
      ) : active.length === 0 ? (
        <p className="px-3 py-3 text-xs text-muted-foreground">
          {i18nRich("Nothing was connected to this at {value0}.", {
            value0: when,
          })}
        </p>
      ) : (
        <ol
          className="max-h-72 overflow-y-auto"
          onWheel={handoffWheelAtBoundary}
        >
          {active.map((placed) => (
            <RelationshipRow
              key={placed.annotation.id}
              placed={placed}
              projectId={projectId}
              unit={unit}
            />
          ))}
        </ol>
      )}
      {timeline.truncated ? (
        <p className="border-t border-border px-3 py-1.5 text-caption text-muted-foreground">
          {i18nT("This entity has more connections than the timeline holds.")}
        </p>
      ) : null}
    </section>
  );
}

function RelationshipRow({
  placed,
  projectId,
  unit,
}: {
  placed: PlacedAnnotation;
  projectId: string | null;
  unit: TimeUnit;
}) {
  const { t: i18nT } = useI18n();
  const { annotation } = placed;
  const href =
    projectId && annotation.target_entity_id
      ? `/projects/${projectId}/entities/${annotation.target_entity_id}`
      : null;
  return (
    <li className="grid min-h-11 grid-cols-[minmax(0,1fr)_auto] items-center gap-2 border-b border-border/70 px-3 py-1.5 text-xs last:border-b-0 odd:bg-muted/10">
      <div className="min-w-0">
        <div className="truncate">
          {href ? (
            <Link
              to={href}
              className="truncate font-medium hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              title={annotation.label}
            >
              {annotation.label}
            </Link>
          ) : (
            <span className="truncate font-medium" title={annotation.label}>
              {annotation.label}
            </span>
          )}
        </div>
        <div className="truncate text-caption text-muted-foreground">
          {annotation.relationship_label}
        </div>
      </div>
      <span className="shrink-0 text-caption tabular-nums text-muted-foreground">
        {validityLabel(placed, unit, i18nT)}
      </span>
    </li>
  );
}

function RelationshipSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-px p-2" aria-label={i18nT("Loading connections")}>
      {[0, 1, 2, 3].map((row) => (
        <div key={row} className="space-y-1 px-1 py-1.5">
          <div className="h-3 w-2/3 animate-pulse rounded bg-muted" />
          <div className="h-2.5 w-1/2 animate-pulse rounded bg-muted" />
        </div>
      ))}
    </div>
  );
}

/**
 * How long a connection held, described at the timeline's own unit.
 *
 * A relationship that existed for eight seconds cannot be summarised by a year,
 * and a bound the source never stated is said to be open rather than filled in.
 */
function validityLabel(
  placed: PlacedAnnotation,
  unit: TimeUnit,
  i18nT: (message: string, values?: Record<string, string | number>) => string,
): string {
  const from = formatAtUnit(placed.startEpochSeconds, unit);
  const to =
    placed.endEpochSeconds === null
      ? null
      : formatAtUnit(placed.endEpochSeconds, unit);
  if (placed.annotation.open_start) {
    return i18nT("Through {value0}", { value0: to ?? from });
  }
  if (to === null) return i18nT("Since {value0}", { value0: from });
  if (to === from) return from;
  return i18nT("{value0} to {value1}", { value0: from, value1: to });
}
