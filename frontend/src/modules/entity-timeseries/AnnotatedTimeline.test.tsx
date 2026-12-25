import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { AnnotatedTimeline } from "./AnnotatedTimeline";
import {
  placeTimeline,
  timelineBounds,
  type EntityTimelinePayload,
} from "./entityTimelineApi";

// No jsdom in this repo, so the first paint is pinned via static markup and
// every interaction is tested through the pure functions in timelineViewport.
const SEASON_START = Date.parse("2024-11-04T00:00:00Z") / 1_000;

function payload(
  overrides: Partial<EntityTimelinePayload> = {},
): EntityTimelinePayload {
  return {
    entity_id: "e-1",
    start: "2024-11-04T00:00:00Z",
    end: "2025-03-01T00:00:00Z",
    has_open_ended: true,
    undated_count: 0,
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
          {
            id: "g-1",
            kind: "event",
            label: "Wisconsin vs Arizona",
            relationship_type: "played_in",
            relationship_label: "Played in",
            direction: "outgoing",
            target_entity_id: "t-1",
            target_entity_type: "game",
            start: "2024-11-15T00:00:00Z",
            end: "2024-11-15T00:00:00Z",
            open_start: false,
            open_end: false,
          },
          {
            id: "g-2",
            kind: "event",
            label: "Wisconsin vs Purdue",
            relationship_type: "played_in",
            relationship_label: "Played in",
            direction: "outgoing",
            target_entity_id: "t-2",
            target_entity_type: "game",
            start: "2025-01-20T00:00:00Z",
            end: "2025-01-20T00:00:00Z",
            open_start: false,
            open_end: false,
          },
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
          {
            id: "s-1",
            kind: "span",
            label: "Wisconsin Badgers",
            relationship_type: "plays_for",
            relationship_label: "Plays for",
            direction: "outgoing",
            target_entity_id: "t-3",
            target_entity_type: "team",
            start: "2024-11-04T00:00:00Z",
            end: null,
            open_start: false,
            open_end: true,
          },
        ],
      },
    ],
    ...overrides,
  };
}

function render(input: EntityTimelinePayload = payload()) {
  const timeline = placeTimeline(input);
  const bounds = timelineBounds(timeline, [], SEASON_START);
  if (!bounds) throw new Error("expected bounds");
  return renderToStaticMarkup(
    <AnnotatedTimeline
      timeline={timeline}
      bounds={bounds}
      selectedEpochSeconds={SEASON_START}
      onSelect={() => {}}
      onClearSelection={() => {}}
      hasSelection={false}
      media={[]}
      projectId="p-1"
      loading={false}
    />,
  );
}

describe("AnnotatedTimeline", () => {
  it("draws a lane per relationship type, named in product language", () => {
    const markup = render();
    expect(markup).toContain("Played in");
    expect(markup).toContain("Plays for");
  });

  it("wraps lane names instead of hiding their meaning behind truncation", () => {
    const longLabel = "Person played for this basketball team";
    const input = payload();
    input.lanes[0] = { ...input.lanes[0], label: longLabel };

    const markup = render(input);

    expect(markup).toContain(longLabel);
    expect(markup).toMatch(
      /data-testid="timeline-lane-label" class="[^"]*break-words[^"]*"/,
    );
    expect(markup).not.toMatch(
      /data-testid="timeline-lane-label" class="[^"]*truncate[^"]*"/,
    );
  });

  it("gives a stint a bar and a game a marker", () => {
    const markup = render();
    // The bar carries its own label because a stint is a thing with a name.
    expect(markup).toContain("Wisconsin Badgers");
    // A marker is too small for text, so it says who it is through its
    // accessible name -- which is also how it is reachable by keyboard.
    expect(markup).toContain("Wisconsin vs Arizona");
    expect(markup).toContain("Wisconsin vs Purdue");
  });

  it("exposes the playhead as a keyboard-operable slider", () => {
    const markup = render();
    expect(markup).toContain('role="slider"');
    expect(markup).toContain('tabindex="0"');
    expect(markup).toMatch(/aria-valuenow="\d+"/);
  });

  it("names every zoom control rather than leaving bare icons", () => {
    // Icon-only chrome without an accessible name is unusable by anyone not
    // looking at it, and unhittable by anyone testing it.
    const markup = render();
    for (const label of [
      "Zoom in",
      "Zoom out",
      "Show the whole timeline",
      "Earlier",
      "Later",
    ]) {
      expect(markup).toContain(`aria-label="${label}"`);
    }
  });

  it("states what it is not showing instead of quietly dropping it", () => {
    const markup = render(
      payload({ truncated: true, total: 9_000, undated_count: 4 }),
    );
    expect(markup).toContain("more connections than one timeline can show");
    expect(markup).toContain("4 connections carry no date");
  });

  it("says nothing extra when the whole picture is on screen", () => {
    const markup = render();
    expect(markup).not.toContain("carry no date");
    expect(markup).not.toContain("more connections than");
  });
});
