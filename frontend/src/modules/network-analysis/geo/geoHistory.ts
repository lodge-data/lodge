/**
 * Every place a moving entity has been, for the "All time" view.
 *
 * Replay answers "where was everyone at this instant". All time answers a
 * different question -- "where has everyone been" -- and the mark builder's
 * one-mark-per-entity rule is exactly wrong for it: a person who lived in
 * Madison, then Chicago, then Madison again is three visits to two places,
 * and the map should show two marks, each carrying its own dates, joined by
 * a faint line in the order the moves happened.
 *
 * SPARSE AND DENSE HISTORY ARE DIFFERENT PICTURES. A governed location history
 * is a handful of dated places; a telematics feed is a ping every thirty
 * seconds. Drawing a mark per ping turns a fleet into a rash, so a source
 * with more distinct places than ``GEO_HISTORY_SPARSE_PLACE_CAP`` is drawn as
 * its trail plus its first and last fix. The rule is stated in terms of the
 * data's own density rather than its storage: a person whose history came
 * from a DataTable still reads as places, and a native feed that pings by the
 * minute still reads as a trail.
 */

import { defineSourceText, getActiveLocale } from "@/lib/i18n";
import { formatDateTimeInZone } from "@/lib/i18n/format";

import type { GeoAssetMark } from "./geoAssetMarks";
import { positionKey } from "./geoCoordinates";
import type {
  GeoTrackFix,
  GeoTrackPosition,
  GeoTrackScene,
  GeoTrackTrail,
} from "./geoTracks";

export interface GeoHistoryInterval {
  fromEpochSeconds: number;
  /** ``null`` is open-ended: still there as far as the source knows. */
  untilEpochSeconds: number | null;
}

/** Distinct places one source may report before it is drawn as a trail. */
export const GEO_HISTORY_SPARSE_PLACE_CAP = 250;

export interface GeoHistory {
  marks: GeoAssetMark[];
  /** Observed movement between places, in time order, one per source. */
  trails: GeoTrackTrail[];
}

interface Visit extends GeoHistoryInterval {
  position: GeoTrackPosition;
}

interface Place {
  position: GeoTrackPosition;
  intervals: GeoHistoryInterval[];
}

interface Source {
  identity: GeoTrackFix;
  visits: Visit[];
  /** Every visit is a valid-time place rather than a telemetry fix. */
  dated: boolean;
}

/** Coordinates within ~1 m are one place: geocoders return the same
 *  centroid for the same city even when a second source adds decimals. */
function placeKey(position: GeoTrackPosition): string {
  return positionKey(position[0], position[1]);
}

function visitsBySource(scene: GeoTrackScene): Source[] {
  const sources = new Map<string, Source>();
  const add = (fix: GeoTrackFix, untilEpochSeconds: number | null, dated: boolean) => {
    const key = `${fix.entityId}:${fix.sourceKey}`;
    let source = sources.get(key);
    if (!source) {
      source = { identity: fix, visits: [], dated };
      sources.set(key, source);
    }
    source.dated &&= dated;
    source.visits.push({
      position: fix.position,
      fromEpochSeconds: fix.epochSeconds,
      untilEpochSeconds,
    });
  };
  for (const fix of scene.fixes) add(fix, fix.epochSeconds, false);
  for (const state of scene.states ?? []) add(state, state.validUntilEpochSeconds, true);
  for (const source of sources.values()) {
    source.visits.sort((a, b) => a.fromEpochSeconds - b.fromEpochSeconds);
  }
  return [...sources.values()];
}

function intervalOf(visit: Visit): GeoHistoryInterval {
  return {
    fromEpochSeconds: visit.fromEpochSeconds,
    untilEpochSeconds: visit.untilEpochSeconds,
  };
}

function intervalEnd(interval: GeoHistoryInterval, windowEnd: number): number {
  return interval.untilEpochSeconds ?? Math.max(windowEnd, interval.fromEpochSeconds);
}

function historyMark(
  { identity, dated }: Pick<Source, "identity" | "dated">,
  windowEnd: number,
  position: GeoTrackPosition,
  intervals: GeoHistoryInterval[],
  current: boolean,
): GeoAssetMark {
  const latest = intervals[intervals.length - 1];
  return {
    entityId: identity.entityId,
    entityName: identity.entityName,
    entityType: identity.entityType,
    sourceKey: identity.sourceKey,
    position,
    atEpochSeconds: latest.fromEpochSeconds,
    ageSeconds: Math.max(0, windowEnd - intervalEnd(latest, windowEnd)),
    // Past places read as the settled grey. The place the entity is now (or
    // was last seen) keeps the live amber for a feed; for a dated place it is
    // the entity's own dot.
    stale: !current,
    dated,
    intervals,
  };
}

export function buildGeoHistory(scene: GeoTrackScene): GeoHistory {
  const windowStart = scene.windowStartEpochSeconds;
  const windowEnd = scene.windowEndEpochSeconds;
  const marks: GeoAssetMark[] = [];
  const trails: GeoTrackTrail[] = [];

  for (const source of visitsBySource(scene)) {
    const { identity, visits } = source;
    const places = new Map<string, Place>();
    for (const visit of visits) {
      const key = placeKey(visit.position);
      const interval = intervalOf(visit);
      const place = places.get(key);
      if (place) place.intervals.push(interval);
      else places.set(key, { position: visit.position, intervals: [interval] });
    }

    const first = visits[0];
    const last = visits[visits.length - 1];
    const currentKey = placeKey(last.position);
    if (places.size <= GEO_HISTORY_SPARSE_PLACE_CAP) {
      for (const [key, place] of places) {
        marks.push(
          historyMark(source, windowEnd, place.position, place.intervals, key === currentKey),
        );
      }
    } else {
      marks.push(historyMark(source, windowEnd, first.position, [intervalOf(first)], false));
      marks.push(historyMark(source, windowEnd, last.position, [intervalOf(last)], true));
    }

    // The line between places, in the order the moves happened. A revisit is
    // a real move back and stays; a repeated report from the same place is
    // not a move and is dropped.
    const path: GeoTrackPosition[] = [];
    const epochSeconds: number[] = [];
    let previousKey: string | null = null;
    for (const visit of visits) {
      const key = placeKey(visit.position);
      if (key === previousKey) continue;
      previousKey = key;
      path.push(visit.position);
      epochSeconds.push(visit.fromEpochSeconds);
    }
    if (path.length >= 2) {
      trails.push({
        entityId: identity.entityId,
        entityName: identity.entityName,
        entityType: identity.entityType,
        sourceKey: identity.sourceKey,
        provenance: "observed",
        path,
        timestamps: epochSeconds.map((epoch) => epoch - windowStart),
        epochSeconds,
      });
    }
  }

  return {
    marks,
    trails,
  };
}

// Valid time is recorded as dates at UTC midnight. Formatting them in the
// browser's zone turns "from January 2026" into "from December 2025" west of
// Greenwich, which is a different claim from the one the source made.
function month(epochSeconds: number): string {
  return formatDateTimeInZone(epochSeconds * 1_000, getActiveLocale(), "UTC", {
    month: "short",
    year: "numeric",
  });
}

/** "Jan 2026 – present", "Jan 2010 – Dec 2017", or "Sep 1, 2026" for a fix. */
export function formatGeoHistoryInterval(interval: GeoHistoryInterval): string {
  if (interval.untilEpochSeconds === null) {
    return defineSourceText("{value0} – present", {
      value0: month(interval.fromEpochSeconds),
    });
  }
  if (interval.untilEpochSeconds === interval.fromEpochSeconds) {
    return formatDateTimeInZone(
      interval.fromEpochSeconds * 1_000,
      getActiveLocale(),
      "UTC",
      { month: "short", day: "numeric", year: "numeric" },
    );
  }
  const fromLabel = month(interval.fromEpochSeconds);
  const untilLabel = month(interval.untilEpochSeconds);
  return fromLabel === untilLabel ? fromLabel : `${fromLabel} – ${untilLabel}`;
}

/** The card's opening lines for a clicked place: one per stay, oldest first. */
export function geoHistoryMarkRows(
  mark: Pick<GeoAssetMark, "intervals">,
): string[] | undefined {
  if (!mark.intervals || mark.intervals.length === 0) return undefined;
  return mark.intervals.map((interval) =>
    defineSourceText("Here {value0}", {
      value0: formatGeoHistoryInterval(interval),
    }),
  );
}
