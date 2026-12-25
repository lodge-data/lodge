import { describe, expect, it } from "vitest";

import {
  MIN_WINDOW_SECONDS,
  ZOOM_STEP,
  brushWindow,
  clampWindow,
  clusterMarkers,
  colorIndexFor,
  epochAtRatio,
  isActiveAt,
  laneIsDense,
  nearestAnnotation,
  occupiedInterval,
  overlapsWindow,
  packSpans,
  panWindow,
  ratioOf,
  trackCount,
  type PlacedAnnotation,
  type TimeWindow,
  windowSpan,
  zoomWindow,
  centerWindowAt,
  resizeWindowEdge,
  wheelZoomFactor,
} from "./timelineViewport";

const BOUNDS: TimeWindow = { startEpochSeconds: 0, endEpochSeconds: 1_000 };

function annotation(
  overrides: Partial<PlacedAnnotation["annotation"]> = {},
): PlacedAnnotation["annotation"] {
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

function placed(
  startEpochSeconds: number,
  endEpochSeconds: number | null,
  overrides: Partial<PlacedAnnotation["annotation"]> = {},
): PlacedAnnotation {
  return {
    annotation: annotation({
      id: `a-${startEpochSeconds}`,
      kind: endEpochSeconds === startEpochSeconds ? "event" : "span",
      ...overrides,
    }),
    startEpochSeconds,
    endEpochSeconds,
  };
}

describe("clampWindow", () => {
  it("keeps a window's width when it is pushed past the end", () => {
    // Shrinking on contact with the edge is what makes a dragged timeline feel
    // like it is slipping. The width survives; only the position moves.
    const held = clampWindow(
      { startEpochSeconds: 900, endEpochSeconds: 1_100 },
      BOUNDS,
    );
    expect(windowSpan(held)).toBe(200);
    expect(held.endEpochSeconds).toBe(1_000);
    expect(held.startEpochSeconds).toBe(800);
  });

  it("never lets a window grow past the data it describes", () => {
    const held = clampWindow(
      { startEpochSeconds: -5_000, endEpochSeconds: 9_000 },
      BOUNDS,
    );
    expect(held).toEqual(BOUNDS);
  });

  it("refuses to collapse below the finest instant the stack speaks in", () => {
    const held = clampWindow(
      { startEpochSeconds: 500, endEpochSeconds: 500 },
      BOUNDS,
    );
    expect(windowSpan(held)).toBe(MIN_WINDOW_SECONDS);
  });

  it("returns the bounds themselves when there is no span to fit into", () => {
    const degenerate = { startEpochSeconds: 42, endEpochSeconds: 42 };
    expect(clampWindow(BOUNDS, degenerate)).toEqual(degenerate);
  });
});

describe("zoomWindow", () => {
  it("keeps the instant under the cursor under the cursor", () => {
    // The property that separates a timeline from two range inputs: a person
    // zooms into the part they are pointing at.
    const view = { startEpochSeconds: 0, endEpochSeconds: 1_000 };
    const focusRatio = 0.25;
    const focus = epochAtRatio(focusRatio, view);
    const zoomed = zoomWindow(view, BOUNDS, 4, focusRatio);
    // Windows are whole seconds, so the anchor can drift by the rounding and
    // no further.
    expect(
      Math.abs(epochAtRatio(focusRatio, zoomed) - focus),
    ).toBeLessThanOrEqual(1);
    expect(windowSpan(zoomed)).toBe(250);
  });

  it("zooming out stops at the full extent instead of overshooting", () => {
    const zoomed = zoomWindow(
      { startEpochSeconds: 400, endEpochSeconds: 600 },
      BOUNDS,
      1 / 100,
      0.5,
    );
    expect(zoomed).toEqual(BOUNDS);
  });

  it("zooming in and back out returns to about where it started", () => {
    const view = { startEpochSeconds: 200, endEpochSeconds: 600 };
    const round = zoomWindow(
      zoomWindow(view, BOUNDS, ZOOM_STEP, 0.5),
      BOUNDS,
      1 / ZOOM_STEP,
      0.5,
    );
    expect(round.startEpochSeconds).toBeCloseTo(view.startEpochSeconds, 0);
    expect(round.endEpochSeconds).toBeCloseTo(view.endEpochSeconds, 0);
  });

  it("ignores a nonsensical factor rather than producing a broken window", () => {
    const view = { startEpochSeconds: 200, endEpochSeconds: 600 };
    expect(zoomWindow(view, BOUNDS, 0, 0.5)).toEqual(view);
  });
});

describe("panWindow", () => {
  it("slides by a fraction of the visible width", () => {
    const panned = panWindow(
      { startEpochSeconds: 400, endEpochSeconds: 600 },
      BOUNDS,
      0.5,
    );
    expect(panned).toEqual({ startEpochSeconds: 500, endEpochSeconds: 700 });
  });

  it("stops at the edge instead of running off it", () => {
    const panned = panWindow(
      { startEpochSeconds: 900, endEpochSeconds: 1_000 },
      BOUNDS,
      5,
    );
    expect(panned).toEqual({ startEpochSeconds: 900, endEpochSeconds: 1_000 });
  });
});

describe("brushWindow", () => {
  it("zooms to the region between two ratios, in either drag direction", () => {
    const view = { startEpochSeconds: 0, endEpochSeconds: 1_000 };
    const forward = brushWindow(0.2, 0.6, view, BOUNDS);
    const backward = brushWindow(0.6, 0.2, view, BOUNDS);
    expect(forward).toEqual({ startEpochSeconds: 200, endEpochSeconds: 600 });
    expect(backward).toEqual(forward);
  });

  it("refuses a brush too small to have been meant", () => {
    // A mis-click must not slam the view to a one-second window.
    const view = { startEpochSeconds: 0, endEpochSeconds: 10 };
    expect(brushWindow(0.5, 0.5, view, BOUNDS)).toBeNull();
  });
});

describe("ratioOf and epochAtRatio", () => {
  it("round-trips a position through the window", () => {
    const view = { startEpochSeconds: 1_000, endEpochSeconds: 2_000 };
    expect(epochAtRatio(ratioOf(1_750, view), view)).toBe(1_750);
  });

  it("reports positions outside the window rather than clamping them", () => {
    // Callers cull off-window annotations by testing the ratio. A clamp here
    // would pile everything earlier than the view onto the left edge.
    const view = { startEpochSeconds: 1_000, endEpochSeconds: 2_000 };
    expect(ratioOf(500, view)).toBeLessThan(0);
    expect(ratioOf(3_000, view)).toBeGreaterThan(1);
  });
});

describe("occupiedInterval", () => {
  it("draws an unclosed span out to the edge of the known world", () => {
    const span = placed(100, null, { open_end: true, kind: "span" });
    expect(occupiedInterval(span, 900)).toEqual({
      startEpochSeconds: 100,
      endEpochSeconds: 900,
    });
  });

  it("draws an unopened span back from the edge of the known world", () => {
    const span = placed(500, 500, { open_start: true, kind: "span" });
    expect(occupiedInterval(span, 100)).toEqual({
      startEpochSeconds: 100,
      endEpochSeconds: 500,
    });
  });
});

describe("overlapsWindow", () => {
  it("keeps a span that straddles the visible window", () => {
    expect(
      overlapsWindow(
        placed(0, 2_000, { kind: "span" }),
        {
          startEpochSeconds: 500,
          endEpochSeconds: 600,
        },
        2_000,
      ),
    ).toBe(true);
  });

  it("drops an annotation entirely outside it", () => {
    expect(
      overlapsWindow(
        placed(10, 20, { kind: "span" }),
        {
          startEpochSeconds: 500,
          endEpochSeconds: 600,
        },
        600,
      ),
    ).toBe(false);
  });
});

describe("isActiveAt", () => {
  it("matches the valid-time rule the relationship SQL applies", () => {
    const stint = placed(100, 200, { kind: "span" });
    expect(isActiveAt(stint, 99)).toBe(false);
    expect(isActiveAt(stint, 100)).toBe(true);
    expect(isActiveAt(stint, 150)).toBe(true);
    expect(isActiveAt(stint, 200)).toBe(true);
    expect(isActiveAt(stint, 201)).toBe(false);
  });

  it("treats an unstated bound as unbounded on that side", () => {
    const since = placed(100, null, { kind: "span", open_end: true });
    expect(isActiveAt(since, 1_000_000)).toBe(true);
    expect(isActiveAt(since, 50)).toBe(false);

    const through = placed(100, 100, { kind: "span", open_start: true });
    expect(isActiveAt(through, 1)).toBe(true);
    expect(isActiveAt(through, 101)).toBe(false);
  });

  it("holds a single-instant event only at its own instant", () => {
    const game = placed(500, 500);
    expect(isActiveAt(game, 500)).toBe(true);
    expect(isActiveAt(game, 501)).toBe(false);
  });
});

describe("clusterMarkers", () => {
  const view = { startEpochSeconds: 0, endEpochSeconds: 1_000 };

  it("draws well-separated markers individually", () => {
    const markers = [placed(0, 0), placed(500, 500), placed(1_000, 1_000)];
    expect(clusterMarkers(markers, view, 1_000, 9)).toHaveLength(3);
  });

  it("merges markers closer together than the minimum gap", () => {
    // A season of games at year zoom is a hundred marks in twenty pixels:
    // drawn individually they are an unclickable smudge.
    const markers = [
      placed(0, 0),
      placed(1, 1),
      placed(2, 2),
      placed(900, 900),
    ];
    const clusters = clusterMarkers(markers, view, 100, 10);
    expect(clusters).toHaveLength(2);
    expect(clusters[0].items).toHaveLength(3);
    expect(clusters[1].items).toHaveLength(1);
  });

  it("anchors a cluster to an actual game instead of an unobserved midpoint", () => {
    const clusters = clusterMarkers(
      [placed(0, 0), placed(10, 10)],
      view,
      100,
      10,
    );
    expect(
      clusters[0].items.some(
        (item) => item.startEpochSeconds === clusters[0].epochSeconds,
      ),
    ).toBe(true);
  });

  it("sits a symmetric cluster on its middle observation", () => {
    const clusters = clusterMarkers(
      [placed(0, 0), placed(10, 10), placed(20, 20)],
      view,
      100,
      10,
    );
    expect(clusters[0].epochSeconds).toBe(10);
  });

  it("returns nothing rather than dividing by a zero width", () => {
    expect(clusterMarkers([placed(0, 0)], view, 0, 9)).toEqual([]);
    expect(
      clusterMarkers(
        [placed(0, 0)],
        { startEpochSeconds: 5, endEpochSeconds: 5 },
        100,
        9,
      ),
    ).toEqual([]);
  });
});

describe("nearestAnnotation", () => {
  const markers = [placed(100, 100), placed(500, 500), placed(900, 900)];

  it("finds the closest marker inside the tolerance", () => {
    expect(nearestAnnotation(markers, 520, 50)?.startEpochSeconds).toBe(500);
  });

  it("returns nothing when the click was on empty track", () => {
    // Clicking near a marker selects it; clicking in empty track moves the
    // playhead where it was clicked. Both gestures must stay distinct.
    expect(nearestAnnotation(markers, 300, 50)).toBeNull();
  });

  it("has no answer for an empty lane", () => {
    expect(nearestAnnotation([], 300, 50)).toBeNull();
  });
});

describe("packSpans", () => {
  const packWindow = { startEpochSeconds: 0, endEpochSeconds: 1000 };
  const WIDTH = 1000; // 1 px per second, so pixel maths reads as seconds

  const spanOf = (
    id: string,
    start: number,
    end: number | null,
  ): PlacedAnnotation => ({
    annotation: {
      id,
      kind: "span",
      label: id,
      relationship_type: "affiliated_with",
      relationship_label: "Affiliated with",
      direction: "outgoing",
      target_entity_id: id,
      target_entity_type: "organization",
      start: new Date(start * 1000).toISOString(),
      end: end === null ? null : new Date(end * 1000).toISOString(),
      open_start: false,
      open_end: end === null,
    },
    startEpochSeconds: start,
    endEpochSeconds: end,
  });

  it("keeps non-overlapping spans on one track", () => {
    const packed = packSpans(
      [spanOf("a", 0, 100), spanOf("b", 400, 500), spanOf("c", 800, 900)],
      packWindow,
      WIDTH,
      1000,
    );
    expect(trackCount(packed)).toBe(1);
  });

  it("stacks concurrent spans instead of drawing them on top of each other", () => {
    // Three concurrent affiliations: the case that rendered as one smear.
    const packed = packSpans(
      [spanOf("a", 0, 900), spanOf("b", 100, 800), spanOf("c", 200, 700)],
      packWindow,
      WIDTH,
      1000,
    );
    expect(trackCount(packed)).toBe(3);
  });

  it("separates bars that merely touch, so labels do not run together", () => {
    const packed = packSpans(
      [spanOf("a", 0, 500), spanOf("b", 500, 900)],
      packWindow,
      WIDTH,
      1000,
    );
    expect(trackCount(packed)).toBe(2);
  });

  it("reuses a track once there is real space between bars", () => {
    const packed = packSpans(
      [spanOf("a", 0, 100), spanOf("b", 300, 400)],
      packWindow,
      WIDTH,
      1000,
    );
    expect(trackCount(packed)).toBe(1);
  });

  it("packs by pixels, so zooming separates bars that collided when zoomed out", () => {
    const wide = { startEpochSeconds: 0, endEpochSeconds: 100000 };
    const spans = [spanOf("a", 0, 100), spanOf("b", 200, 300)];
    expect(trackCount(packSpans(spans, wide, WIDTH, 100000))).toBe(2);
    expect(trackCount(packSpans(spans, packWindow, WIDTH, 1000))).toBe(1);
  });

  it("gives the longest span the top track when starts tie", () => {
    const packed = packSpans(
      [spanOf("short", 0, 100), spanOf("long", 0, 900)],
      packWindow,
      WIDTH,
      1000,
    );
    expect(
      packed.find((item) => item.span.annotation.id === "long")?.track,
    ).toBe(0);
  });

  it("draws an unclosed span out to the supplied edge", () => {
    const packed = packSpans(
      [spanOf("open", 0, null), spanOf("later", 500, 600)],
      packWindow,
      WIDTH,
      1000,
    );
    expect(trackCount(packed)).toBe(2);
  });
});

describe("colorIndexFor", () => {
  const annotationFor = (id: string, target: string | null) => ({
    id,
    kind: "span" as const,
    label: id,
    relationship_type: "affiliated_with",
    relationship_label: "Affiliated with",
    direction: "outgoing",
    target_entity_id: target,
    target_entity_type: "organization",
    start: "2020-01-01T00:00:00Z",
    end: null,
    open_start: false,
    open_end: false,
  });

  it("is stable for the same target across renders", () => {
    expect(colorIndexFor(annotationFor("a", "org-1"), 8)).toBe(
      colorIndexFor(annotationFor("other-row-id", "org-1"), 8),
    );
  });

  it("stays inside the palette", () => {
    for (const id of ["a", "b", "c", "d", "e", "f", "g", "h"]) {
      const index = colorIndexFor(annotationFor(id, id), 6);
      expect(index).toBeGreaterThanOrEqual(0);
      expect(index).toBeLessThan(6);
    }
  });

  it("falls back to the label when there is no target", () => {
    expect(colorIndexFor(annotationFor("x", null), 8)).toBe(
      colorIndexFor(annotationFor("x", null), 8),
    );
  });
});

describe("laneIsDense", () => {
  it("keeps bars when annotations have room to be read", () => {
    // 6 affiliations across 1200px is 200px each: a bar with a label fits.
    expect(laneIsDense(6, 1200)).toBe(false);
  });

  it("switches to occurrences when bars would be thinner than their labels", () => {
    // 172 game appearances across 1200px is 7px each -- the case that rendered
    // as one unreadable band of overlapping names.
    expect(laneIsDense(172, 1200)).toBe(true);
  });

  it("treats a single annotation as sparse whatever the width", () => {
    expect(laneIsDense(1, 10)).toBe(false);
    expect(laneIsDense(0, 1200)).toBe(false);
  });

  it("depends on width, so the same lane changes form as the pane resizes", () => {
    expect(laneIsDense(60, 2400)).toBe(false);
    expect(laneIsDense(60, 600)).toBe(true);
  });

  it("does not divide by a zero width before layout has measured", () => {
    expect(laneIsDense(50, 0)).toBe(false);
  });
});

describe("editing-timeline navigation", () => {
  const bounds = { startEpochSeconds: 0, endEpochSeconds: 1_000 };
  const view = { startEpochSeconds: 200, endEpochSeconds: 400 };

  it("zooms in for a pinch-in and out for a pinch-out, scaled by distance", () => {
    expect(wheelZoomFactor(-10)).toBeGreaterThan(1);
    expect(wheelZoomFactor(10)).toBeLessThan(1);
    expect(wheelZoomFactor(-100)).toBeGreaterThan(wheelZoomFactor(-10));
    // A single huge mouse notch is capped rather than leaping to the limit.
    expect(wheelZoomFactor(-5_000)).toBe(wheelZoomFactor(-200));
  });

  it("drags one edge of the visible range while the other stays put", () => {
    expect(resizeWindowEdge(view, bounds, "end", 600)).toEqual({
      startEpochSeconds: 200,
      endEpochSeconds: 600,
    });
    expect(resizeWindowEdge(view, bounds, "start", 50)).toEqual({
      startEpochSeconds: 50,
      endEpochSeconds: 400,
    });
  });

  it("never lets an edge cross the other one", () => {
    const squeezed = resizeWindowEdge(view, bounds, "start", 900);
    expect(squeezed.endEpochSeconds).toBe(400);
    expect(squeezed.startEpochSeconds).toBeLessThan(400);
  });

  it("centres the range on a clicked instant without changing its width", () => {
    expect(centerWindowAt(view, bounds, 700)).toEqual({
      startEpochSeconds: 600,
      endEpochSeconds: 800,
    });
    expect(centerWindowAt(view, bounds, 990)).toEqual({
      startEpochSeconds: 800,
      endEpochSeconds: 1_000,
    });
  });
});
