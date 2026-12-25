/**
 * The one request that feeds the annotated timeline.
 *
 * Everything the timeline draws -- the games, the stints, the names, the ranges
 * -- arrives together and is then read locally. That is deliberate: the
 * previous surface asked the server which relationships were live every time
 * the playhead moved, which is the same question over and over at fourteen
 * seconds an answer. Valid time is already in the payload, so the answer is a
 * comparison, not a round trip.
 */

import { useMemo } from "react";

import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import type { EntityTimeSeriesSnapshot } from "@/modules/network-analysis/useEntityTimeSeriesSnapshot";

import { epochSecondsOf } from "./timelineScale";
import {
  isActiveAt,
  type PlacedAnnotation,
  type TimeWindow,
  type TimelineAnnotation,
} from "./timelineViewport";

export interface TimelineDensityBucket {
  start: string;
  end: string;
  count: number;
}

export interface EntityTimelineLane {
  key: string;
  label: string;
  relationship_type: string;
  direction: string;
  /** Every annotation in this lane, including the ones the cap withheld. */
  count: number;
  annotations: TimelineAnnotation[];
  density: TimelineDensityBucket[];
  truncated: boolean;
}

export interface EntityTimelinePayload {
  entity_id: string;
  start: string | null;
  end: string | null;
  has_open_ended: boolean;
  lanes: EntityTimelineLane[];
  undated_count: number;
  scanned: number;
  total: number;
  truncated: boolean;
}

/** A lane with its stamps resolved once, rather than on every pan and zoom. */
export interface PlacedLane {
  key: string;
  label: string;
  relationshipType: string;
  direction: string;
  count: number;
  truncated: boolean;
  events: PlacedAnnotation[];
  spans: PlacedAnnotation[];
  density: Array<{
    startEpochSeconds: number;
    endEpochSeconds: number;
    count: number;
  }>;
}

export interface PlacedTimeline {
  lanes: PlacedLane[];
  startEpochSeconds: number | null;
  endEpochSeconds: number | null;
  hasOpenEnded: boolean;
  undatedCount: number;
  /** True when the entity has more relationships than the read scanned. */
  truncated: boolean;
  total: number;
}

const EMPTY_TIMELINE: PlacedTimeline = {
  lanes: [],
  startEpochSeconds: null,
  endEpochSeconds: null,
  hasOpenEnded: false,
  undatedCount: 0,
  truncated: false,
  total: 0,
};

export function entityTimelinePath(
  entityId: string | null,
  projectId: string | null,
): string | null {
  if (!entityId) return null;
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  const query = params.toString();
  return `/ontology/entities/${encodeURIComponent(entityId)}/timeline${
    query ? `?${query}` : ""
  }`;
}

/**
 * Resolve every ISO stamp in the payload to epoch seconds, once.
 *
 * Parsing dates inside a render that runs on every pointer move is the kind of
 * work that turns a smooth drag into a stutter on a five-hundred-event lane.
 */
export function placeTimeline(
  payload: EntityTimelinePayload | null,
): PlacedTimeline {
  if (!payload) return EMPTY_TIMELINE;
  const lanes: PlacedLane[] = [];
  for (const lane of payload.lanes) {
    const events: PlacedAnnotation[] = [];
    const spans: PlacedAnnotation[] = [];
    for (const annotation of lane.annotations) {
      const startEpochSeconds = epochSecondsOf(annotation.start);
      if (startEpochSeconds === null) continue;
      const placed: PlacedAnnotation = {
        annotation,
        startEpochSeconds,
        endEpochSeconds: epochSecondsOf(annotation.end),
      };
      if (annotation.kind === "event") events.push(placed);
      else spans.push(placed);
    }
    if (
      events.length === 0 &&
      spans.length === 0 &&
      lane.density.length === 0
    ) {
      continue;
    }
    lanes.push({
      key: lane.key,
      label: lane.label,
      relationshipType: lane.relationship_type,
      direction: lane.direction,
      count: lane.count,
      truncated: lane.truncated,
      events,
      spans,
      density: lane.density.flatMap((bucket) => {
        const startEpochSeconds = epochSecondsOf(bucket.start);
        const endEpochSeconds = epochSecondsOf(bucket.end);
        if (startEpochSeconds === null || endEpochSeconds === null) return [];
        return [{ startEpochSeconds, endEpochSeconds, count: bucket.count }];
      }),
    });
  }
  return {
    lanes,
    startEpochSeconds: epochSecondsOf(payload.start),
    endEpochSeconds: epochSecondsOf(payload.end),
    hasOpenEnded: payload.has_open_ended,
    undatedCount: payload.undated_count,
    truncated: payload.truncated,
    total: payload.total,
  };
}

/**
 * Which annotations held at one instant, newest-starting first.
 *
 * This is the relationships panel: the same question the server answers for
 * `valid_at`, answered against data already on the page.
 */
export function annotationsActiveAt(
  timeline: PlacedTimeline,
  epochSeconds: number,
): PlacedAnnotation[] {
  const active: PlacedAnnotation[] = [];
  for (const lane of timeline.lanes) {
    for (const placed of [...lane.spans, ...lane.events]) {
      if (isActiveAt(placed, epochSeconds)) active.push(placed);
    }
  }
  active.sort(
    (left, right) => right.startEpochSeconds - left.startEpochSeconds,
  );
  return active;
}

/** Fetch and place an entity's annotated timeline. */
export function useEntityTimeline(
  entityId: string | null,
  projectId: string | null,
): {
  timeline: PlacedTimeline;
  loading: boolean;
  error: string | null;
} {
  const state = useAssetFetch<EntityTimelinePayload>(
    entityTimelinePath(entityId, projectId),
  );
  const payload = state.status === "ready" ? state.data : null;
  const timeline = useMemo(() => placeTimeline(payload), [payload]);
  return {
    timeline,
    loading: state.status === "loading",
    error: state.status === "error" ? String(state.message) : null,
  };
}

/**
 * The widest interval the timeline should let a person reach.
 *
 * Wider than the annotations alone: values observed before the first
 * relationship and media captured after the last one are still part of this
 * entity's story, and an axis that stopped at the edges would put them out of
 * reach with no way to tell they exist.
 */
export function timelineBounds(
  timeline: PlacedTimeline,
  extra: Array<number | null>,
  nowEpochSeconds: number,
): TimeWindow | null {
  const stamps = [
    timeline.startEpochSeconds,
    timeline.endEpochSeconds,
    ...extra,
  ].filter((value): value is number => value !== null);
  if (stamps.length === 0) return null;
  const start = Math.min(...stamps);
  // An open-ended fact still holds, so the axis has to reach the present or its
  // bar would stop at the last thing that happened to be written down.
  const end = Math.max(
    ...stamps,
    timeline.hasOpenEnded ? nowEpochSeconds : start,
  );
  return {
    startEpochSeconds: start,
    endEpochSeconds: Math.max(end, start + 1),
  };
}

/**
 * The interval an entity's values were observed over, at full precision.
 *
 * Reading only the year here was what collapsed sub-year data to a single point
 * and disabled the control.
 */
export function snapshotValueRange(
  snapshot: EntityTimeSeriesSnapshot | null,
  asOfEpochSeconds: number,
): TimeWindow | null {
  if (!snapshot) return null;
  const firsts = snapshot.values
    .map((value) => epochSecondsOf(value.first_observed_at))
    .filter((seconds): seconds is number => seconds !== null);
  const lasts = snapshot.values
    .map((value) => epochSecondsOf(value.last_observed_at))
    .filter((seconds): seconds is number => seconds !== null);
  if (firsts.length === 0 || lasts.length === 0) return null;
  return {
    startEpochSeconds: Math.min(...firsts),
    endEpochSeconds: snapshot.values.some(
      (value) => value.has_open_ended_interval,
    )
      ? Math.max(asOfEpochSeconds, ...lasts)
      : Math.max(...lasts),
  };
}
