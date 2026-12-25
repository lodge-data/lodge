import { useMemo, useState } from "react";

import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import { outsideValidWindow } from "./graph-types";
import type { GraphEdge } from "./types";

export interface NetworkTimelineState {
  asOfEpochSeconds: number | null;
  setAsOfEpochSeconds: (value: number | null) => void;
  validTimeDomain: [number, number] | null;
  scrubberRenderable: boolean;
  activeEdgeCount: number;
  totalTimedEdgeCount: number;
}

export interface NetworkTimelineClock {
  playheadEpochSeconds: number;
  setPlayhead: (epochSeconds: number) => void;
}

export function useNetworkTimeline(
  binaryGraph: PackedNetworkBinaryGraph | null,
  edges: GraphEdge[],
  clock?: NetworkTimelineClock,
): NetworkTimelineState {
  const [localAsOfEpochSeconds, setLocalAsOfEpochSeconds] = useState<
    number | null
  >(null);
  const [allTime, setAllTime] = useState(true);
  const asOfEpochSeconds = clock
    ? allTime
      ? null
      : clock.playheadEpochSeconds
    : localAsOfEpochSeconds;
  const timeline = useMemo(
    () => collectTimeline(binaryGraph, edges, asOfEpochSeconds),
    [asOfEpochSeconds, binaryGraph, edges],
  );
  const scrubberRenderable =
    timeline.validTimeDomain !== null &&
    new Date(timeline.validTimeDomain[0] * 1000).getUTCFullYear() <
      new Date(timeline.validTimeDomain[1] * 1000).getUTCFullYear();

  const effectiveAsOf =
    scrubberRenderable &&
    asOfEpochSeconds !== null &&
    timeline.validTimeDomain !== null &&
    asOfEpochSeconds >= timeline.validTimeDomain[0] &&
    asOfEpochSeconds <= timeline.validTimeDomain[1]
      ? asOfEpochSeconds
      : null;

  const setAsOfEpochSeconds = (value: number | null) => {
    if (!clock) {
      setLocalAsOfEpochSeconds(value);
      return;
    }
    setAllTime(value === null);
    if (value !== null) clock.setPlayhead(value);
  };

  return {
    asOfEpochSeconds: effectiveAsOf,
    setAsOfEpochSeconds,
    validTimeDomain: timeline.validTimeDomain,
    scrubberRenderable,
    activeEdgeCount: timeline.activeEdgeCount,
    totalTimedEdgeCount: timeline.totalTimedEdgeCount,
  };
}

export function collectTimeline(
  binaryGraph: PackedNetworkBinaryGraph | null,
  edges: GraphEdge[],
  asOfEpochSeconds: number | null,
): Pick<
  NetworkTimelineState,
  "validTimeDomain" | "activeEdgeCount" | "totalTimedEdgeCount"
> {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  let activeEdgeCount = 0;
  let totalTimedEdgeCount = 0;
  const packedFrom = binaryGraph?.arrays.edgeValidFrom;
  const packedTo = binaryGraph?.arrays.edgeValidTo;
  if (packedFrom && packedTo && packedFrom.length > 0) {
    for (let index = 0; index < packedFrom.length; index += 1) {
      const from = packedFrom[index] ?? NaN;
      const to = packedTo[index] ?? NaN;
      const validFrom = Number.isNaN(from) ? null : from;
      const validTo = Number.isNaN(to) ? null : to;
      if (validFrom !== null) {
        min = Math.min(min, validFrom);
        max = Math.max(max, validFrom);
      }
      if (validTo !== null) {
        min = Math.min(min, validTo);
        max = Math.max(max, validTo);
      }
      if (validFrom !== null || validTo !== null) {
        totalTimedEdgeCount += 1;
        if (
          asOfEpochSeconds === null ||
          !outsideValidWindow(validFrom, validTo, asOfEpochSeconds)
        ) {
          activeEdgeCount += 1;
        }
      }
    }
  } else {
    for (const edge of edges) {
      const validFrom = edge.valid_from ?? null;
      const validTo = edge.valid_to ?? null;
      if (validFrom !== null) {
        min = Math.min(min, validFrom);
        max = Math.max(max, validFrom);
      }
      if (validTo !== null) {
        min = Math.min(min, validTo);
        max = Math.max(max, validTo);
      }
      if (validFrom !== null || validTo !== null) {
        totalTimedEdgeCount += 1;
        if (
          asOfEpochSeconds === null ||
          !outsideValidWindow(validFrom, validTo, asOfEpochSeconds)
        ) {
          activeEdgeCount += 1;
        }
      }
    }
  }
  // Entities carry windows of their own, and the scrubber must span them:
  // a project whose only valid time is an alert's onset and expiry has no
  // timed edge at all, and a domain built from edges alone would leave its
  // whole story outside the track. Counted into the extent, not into the
  // edge counts, which say what they say.
  const nodeFrom = binaryGraph?.arrays.nodeValidFrom;
  const nodeTo = binaryGraph?.arrays.nodeValidTo;
  for (const bounds of [nodeFrom, nodeTo]) {
    if (!bounds) continue;
    for (let index = 0; index < bounds.length; index += 1) {
      const value = bounds[index] ?? NaN;
      if (!Number.isFinite(value)) continue;
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
  }
  return {
    validTimeDomain:
      Number.isFinite(min) && Number.isFinite(max) ? [min, max] : null,
    activeEdgeCount,
    totalTimedEdgeCount,
  };
}
