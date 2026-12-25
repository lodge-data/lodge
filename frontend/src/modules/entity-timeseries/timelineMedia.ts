import type { Citation } from "@/modules/lineage/api";
import {
  entityMediaCitations,
  entityMediaKind,
  entityMediaUrl,
  operationalMediaMetadata,
  type EntityMediaKind,
} from "@/modules/network-analysis/entityMedia";

import { epochSecondsOf } from "./timelineScale";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export interface TimelineMediaMarker {
  id: string;
  epochSeconds: number;
  caption: LocalizedText;
  sourceLabel: string | null;
  url: string;
  kind: EntityMediaKind;
}

export interface TimelineMediaSet {
  markers: TimelineMediaMarker[];
  /** Media that carries no capture time and therefore cannot be placed.
   * Counted rather than dropped silently: an operator who attached ten
   * images should not see six on the timeline with no explanation. */
  undatedCount: number;
}

/**
 * Place an entity's media on its timeline.
 *
 * Evidence is only meaningful next to the values it explains. A crop of the
 * object at 6:12:03 belongs at 6:12:03 on the slider, so an operator can see
 * that the position jumped at the same instant the camera saw something new.
 */
export function timelineMediaMarkers(
  citations: Citation[] | null | undefined,
  projectId: string | null,
): TimelineMediaSet {
  if (!citations || !projectId) return { markers: [], undatedCount: 0 };
  const markers: TimelineMediaMarker[] = [];
  let undatedCount = 0;
  for (const citation of entityMediaCitations(citations)) {
    const metadata = operationalMediaMetadata(citation);
    const epochSeconds = epochSecondsOf(metadata.captured_at);
    if (epochSeconds === null) {
      undatedCount += 1;
      continue;
    }
    markers.push({
      id: citation.other_id,
      epochSeconds,
      caption:
        metadata.caption ?? citation.other_name ?? defineText("Attached media"),
      sourceLabel: metadata.source_label ?? null,
      url: entityMediaUrl(projectId, citation.other_id),
      kind: entityMediaKind(citation),
    });
  }
  markers.sort((a, b) => a.epochSeconds - b.epochSeconds);
  return { markers, undatedCount };
}

/**
 * Widen a value range so attached media stays reachable.
 *
 * A photograph taken before the first recorded value is still evidence about
 * this object. If the slider stopped at the first value, that image would sit
 * off the left edge with no way to reach it.
 */
export function rangeIncludingMedia(
  range: { startEpochSeconds: number; endEpochSeconds: number },
  markers: TimelineMediaMarker[],
): { startEpochSeconds: number; endEpochSeconds: number } {
  if (markers.length === 0) return range;
  const stamps = markers.map((marker) => marker.epochSeconds);
  return {
    startEpochSeconds: Math.min(range.startEpochSeconds, ...stamps),
    endEpochSeconds: Math.max(range.endEpochSeconds, ...stamps),
  };
}
