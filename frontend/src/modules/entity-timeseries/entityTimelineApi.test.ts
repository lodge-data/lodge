import { describe, expect, it } from "vitest";

import {
  annotationsActiveAt,
  placeTimeline,
  timelineBounds,
  type EntityTimelinePayload,
} from "./entityTimelineApi";
import type { TimelineAnnotation } from "./timelineViewport";

const DAY = 86_400;

function annotation(
  overrides: Partial<TimelineAnnotation> = {},
): TimelineAnnotation {
  return {
    id: "a-1",
    kind: "event",
    label: "Game 1",
    relationship_type: "played_in",
    relationship_label: "Played in",
    direction: "outgoing",
    target_entity_id: "t-1",
    target_entity_type: "game",
    start: "2024-01-01T00:00:00Z",
    end: "2024-01-01T00:00:00Z",
    open_start: false,
    open_end: false,
    ...overrides,
  };
}

describe("placeTimeline", () => {
  const payload: EntityTimelinePayload = {
    entity_id: "e-1",
    start: "2024-11-01T00:00:00Z",
    end: "2025-03-01T00:00:00Z",
    has_open_ended: true,
    undated_count: 2,
    scanned: 3,
    total: 3,
    truncated: false,
    lanes: [
      {
        key: "played_in:outgoing",
        label: "Played in",
        relationship_type: "played_in",
        direction: "outgoing",
        count: 2,
        truncated: false,
        density: [],
        annotations: [
          annotation({
            id: "g-1",
            start: "2024-11-01T00:00:00Z",
            end: "2024-11-01T00:00:00Z",
          }),
          annotation({
            id: "g-2",
            start: "not-a-date",
            end: "not-a-date",
          }),
        ],
      },
      {
        key: "plays_for:outgoing",
        label: "Plays for",
        relationship_type: "plays_for",
        direction: "outgoing",
        count: 1,
        truncated: false,
        density: [
          {
            start: "2024-11-01T00:00:00Z",
            end: "2025-03-01T00:00:00Z",
            count: 4,
          },
        ],
        annotations: [
          annotation({
            id: "s-1",
            kind: "span",
            label: "Wisconsin Badgers",
            relationship_label: "Plays for",
            start: "2024-11-01T00:00:00Z",
            end: null,
            open_end: true,
          }),
        ],
      },
    ],
  };

  it("splits each lane into markers and bars", () => {
    const timeline = placeTimeline(payload);
    expect(timeline.lanes[0].events).toHaveLength(1);
    expect(timeline.lanes[0].spans).toHaveLength(0);
    expect(timeline.lanes[1].spans).toHaveLength(1);
    expect(timeline.lanes[1].spans[0].endEpochSeconds).toBeNull();
  });

  it("drops an annotation whose stamp cannot be read at all", () => {
    // A NaN position would be drawn at left: NaN%, which silently vanishes.
    // Dropping it deliberately is the same outcome, decided rather than
    // stumbled into.
    expect(
      placeTimeline(payload).lanes[0].events.map((e) => e.annotation.id),
    ).toEqual(["g-1"]);
  });

  it("carries the range and the caveats through", () => {
    const timeline = placeTimeline(payload);
    expect(timeline.startEpochSeconds).toBe(
      Date.parse("2024-11-01T00:00:00Z") / 1_000,
    );
    expect(timeline.hasOpenEnded).toBe(true);
    expect(timeline.undatedCount).toBe(2);
  });

  it("has an empty shape for no payload at all", () => {
    const empty = placeTimeline(null);
    expect(empty.lanes).toEqual([]);
    expect(empty.startEpochSeconds).toBeNull();
  });
});

describe("annotationsActiveAt", () => {
  const timeline = placeTimeline({
    entity_id: "e-1",
    start: "2024-11-01T00:00:00Z",
    end: "2025-03-01T00:00:00Z",
    has_open_ended: true,
    undated_count: 0,
    scanned: 2,
    total: 2,
    truncated: false,
    lanes: [
      {
        key: "played_in:outgoing",
        label: "Played in",
        relationship_type: "played_in",
        direction: "outgoing",
        count: 1,
        truncated: false,
        density: [],
        annotations: [
          annotation({
            id: "g-1",
            start: "2024-12-01T00:00:00Z",
            end: "2024-12-01T00:00:00Z",
          }),
        ],
      },
      {
        key: "plays_for:outgoing",
        label: "Plays for",
        relationship_type: "plays_for",
        direction: "outgoing",
        count: 1,
        truncated: false,
        density: [],
        annotations: [
          annotation({
            id: "s-1",
            kind: "span",
            start: "2024-11-01T00:00:00Z",
            end: null,
            open_end: true,
          }),
        ],
      },
    ],
  });
  const gameInstant = Date.parse("2024-12-01T00:00:00Z") / 1_000;

  it("answers the same question the server answers for valid_at", () => {
    const active = annotationsActiveAt(timeline, gameInstant);
    expect(active.map((item) => item.annotation.id).sort()).toEqual([
      "g-1",
      "s-1",
    ]);
  });

  it("leaves out a game the playhead is not standing on", () => {
    const active = annotationsActiveAt(timeline, gameInstant + DAY);
    expect(active.map((item) => item.annotation.id)).toEqual(["s-1"]);
  });

  it("has nothing to report before anything had begun", () => {
    expect(
      annotationsActiveAt(timeline, Date.parse("2020-01-01Z") / 1_000),
    ).toEqual([]);
  });
});

describe("timelineBounds", () => {
  const timeline = placeTimeline({
    entity_id: "e-1",
    start: "2024-01-01T00:00:00Z",
    end: "2024-06-01T00:00:00Z",
    has_open_ended: false,
    undated_count: 0,
    scanned: 0,
    total: 0,
    truncated: false,
    lanes: [],
  });
  const now = Date.parse("2026-01-01T00:00:00Z") / 1_000;

  it("widens past the annotations to keep values and media reachable", () => {
    // A photograph taken before the first recorded connection is still evidence
    // about this entity. An axis that stopped at the annotations would leave it
    // off the edge with no way to reach it.
    const earlier = Date.parse("2020-01-01T00:00:00Z") / 1_000;
    const bounds = timelineBounds(timeline, [earlier], now);
    expect(bounds?.startEpochSeconds).toBe(earlier);
  });

  it("reaches the present only when something is still open-ended", () => {
    const closed = timelineBounds(timeline, [], now);
    expect(closed?.endEpochSeconds).toBe(
      Date.parse("2024-06-01T00:00:00Z") / 1_000,
    );

    const open = timelineBounds({ ...timeline, hasOpenEnded: true }, [], now);
    expect(open?.endEpochSeconds).toBe(now);
  });

  it("has no bounds at all when nothing carries a date", () => {
    expect(timelineBounds(placeTimeline(null), [null], now)).toBeNull();
  });

  it("always leaves a non-zero width for the axis to divide by", () => {
    const instant = Date.parse("2024-01-01T00:00:00Z") / 1_000;
    const bounds = timelineBounds(placeTimeline(null), [instant], now);
    expect(bounds?.endEpochSeconds).toBeGreaterThan(
      bounds?.startEpochSeconds ?? 0,
    );
  });
});
