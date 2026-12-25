import { describe, expect, it } from "vitest";

import {
  advanceGeoTemporalSelection,
  createDefaultGeoTemporalSelection,
  GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS,
  GEO_TEMPORAL_MAX_WINDOW_SECONDS,
  geoTemporalWindowKey,
  parseGeoTemporalSelection,
  selectionForCustomWindow,
  selectionContainingPlayhead,
  serialiseGeoTemporalSelection,
  withGeoTemporalPlayhead,
  isDefaultShapedSelection,
  snapToValidTimeBoundary,
  validTimeBoundaries,
} from "./geoTemporal";

const NOW = 1_700_000_000;

describe("geographic temporal state", () => {
  it("starts paused at the end of a bounded recent window", () => {
    const selection = createDefaultGeoTemporalSelection(NOW);
    expect(selection).toEqual({
      startEpochSeconds: NOW - GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS,
      endEpochSeconds: NOW,
      playheadEpochSeconds: NOW,
      // The rate follows the window: a 30-day default replays in about two
      // minutes. At the old fixed 60x it would have taken twelve hours.
      // A month-wide window replays in ~30s at a day per second; before
      // the coarse rates existed it was pinned to the 6 hr/s ceiling.
      rate: 86_400,
    });
  });

  it("round-trips the persisted wire shape", () => {
    const selection = createDefaultGeoTemporalSelection(NOW);
    expect(
      parseGeoTemporalSelection(serialiseGeoTemporalSelection(selection)),
    ).toEqual(selection);
  });

  it("rejects malformed, reversed, oversized, and unsupported-rate state", () => {
    expect(parseGeoTemporalSelection(null)).toBeNull();
    expect(
      parseGeoTemporalSelection({
        start_epoch_seconds: NOW,
        end_epoch_seconds: NOW - 1,
        playhead_epoch_seconds: NOW,
        rate: 60,
      }),
    ).toBeNull();
    expect(
      parseGeoTemporalSelection({
        start_epoch_seconds: NOW - GEO_TEMPORAL_MAX_WINDOW_SECONDS - 1,
        end_epoch_seconds: NOW,
        playhead_epoch_seconds: NOW,
        rate: 60,
      }),
    ).toBeNull();
    expect(
      parseGeoTemporalSelection({
        start_epoch_seconds: NOW - 3_600,
        end_epoch_seconds: NOW,
        playhead_epoch_seconds: NOW,
        rate: 99,
      }),
    ).toBeNull();
  });

  it("moves on the data clock and stops exactly at the window end", () => {
    const start = selectionForCustomWindow(NOW - 3_600, NOW);
    expect(start).not.toBeNull();
    const atStart = withGeoTemporalPlayhead(start!, NOW - 3_600);
    expect(advanceGeoTemporalSelection(atStart, 10).playheadEpochSeconds).toBe(
      NOW - 3_000,
    );
    expect(
      advanceGeoTemporalSelection(atStart, 10_000).playheadEpochSeconds,
    ).toBe(NOW);
  });

  it("keeps sub-second playhead precision for smooth frame animation", () => {
    // A minute-wide window plays at real time, so a 120 Hz frame advances the
    // clock by a fraction of a second. The playhead must carry that fraction
    // rather than truncating to whole seconds, or playback visibly steps.
    const window = selectionForCustomWindow(NOW - 60, NOW);
    expect(window).not.toBeNull();
    expect(window!.rate).toBe(1);
    const selection = withGeoTemporalPlayhead(window!, NOW - 60);
    const next = advanceGeoTemporalSelection(selection, 1 / 120);
    expect(next.playheadEpochSeconds).toBeCloseTo(NOW - 60 + 1 / 120, 6);
    // The wire shape stays whole-second.
    expect(serialiseGeoTemporalSelection(next).playhead_epoch_seconds).toBe(
      NOW - 60,
    );
  });

  it("does not refetch when only the playhead changes", () => {
    const selection = createDefaultGeoTemporalSelection(NOW);
    expect(
      geoTemporalWindowKey(withGeoTemporalPlayhead(selection, NOW - 60)),
    ).toBe(geoTemporalWindowKey(selection));
  });

  it("shifts the shared window when another projection selects a distant time", () => {
    const selection = createDefaultGeoTemporalSelection(NOW);
    const historical = selectionContainingPlayhead(selection, 946_684_800);

    expect(historical.playheadEpochSeconds).toBe(946_684_800);
    expect(historical.startEpochSeconds).toBe(946_684_800);
    expect(historical.endEpochSeconds - historical.startEpochSeconds).toBe(
      GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS,
    );
  });
});

describe("valid-time boundaries", () => {
  it("collects change instants sorted and deduplicated", () => {
    // A validFrom changes membership AT its value; an inclusive validTo one
    // second AFTER it -- so an upper bound of 20 yields boundary 21, and a
    // playhead of 25 snaps past the expiry instead of back onto it.
    expect(
      validTimeBoundaries(
        Float64Array.from([30, NaN, 10]),
        Float64Array.from([20, 30, NaN]),
      ),
    ).toEqual([10, 21, 30, 31]);
  });

  it("snaps a playhead past an inclusive expiry beyond it, not onto it", () => {
    // One roster edge 100..200. At playhead 500 the edge is expired; the
    // snapped instant must agree, or the scrubber label would say 500 while
    // the scene answered for the last valid second.
    const boundaries = validTimeBoundaries(
      Float64Array.from([100]),
      Float64Array.from([200]),
    );
    expect(boundaries).toEqual([100, 201]);
    expect(snapToValidTimeBoundary(boundaries, 500)).toBe(201);
    expect(snapToValidTimeBoundary(boundaries, 200)).toBe(100);
  });

  it("snaps the playhead to the last boundary at or before it", () => {
    const boundaries = [10, 20, 30];
    expect(snapToValidTimeBoundary(boundaries, 25)).toBe(20);
    expect(snapToValidTimeBoundary(boundaries, 30)).toBe(30);
    expect(snapToValidTimeBoundary(boundaries, 1_000)).toBe(30);
    // Before anything is valid: one stable instant earlier than the first
    // boundary, so "nothing yet" is the same scene for every such playhead.
    expect(snapToValidTimeBoundary(boundaries, 5)).toBe(9);
    // No valid time anywhere means no temporal question at all.
    expect(snapToValidTimeBoundary([], 5)).toBeNull();
  });
});

describe("default-shaped selections", () => {
  it("recognizes the untouched default at any creation time", () => {
    expect(
      isDefaultShapedSelection(createDefaultGeoTemporalSelection(NOW)),
    ).toBe(true);
    expect(
      isDefaultShapedSelection(
        createDefaultGeoTemporalSelection(NOW - 999_999),
      ),
    ).toBe(true);
  });

  it("recognizes a default saved under an earlier rate ladder", () => {
    // Workspaces saved before the coarse rates carry 6 hr/s on the default
    // window; the shape check must not re-lock them on the old constant.
    const legacy = {
      ...createDefaultGeoTemporalSelection(NOW),
      rate: 21_600 as const,
    };
    expect(isDefaultShapedSelection(legacy)).toBe(true);
  });

  it("treats a scrubbed or resized window as a choice", () => {
    const scrubbed = {
      ...createDefaultGeoTemporalSelection(NOW),
      playheadEpochSeconds: NOW - 3_600,
    };
    expect(isDefaultShapedSelection(scrubbed)).toBe(false);
    const resized = {
      ...createDefaultGeoTemporalSelection(NOW),
      startEpochSeconds: NOW - 10 * 366 * 86_400,
    };
    expect(isDefaultShapedSelection(resized)).toBe(false);
  });
});

describe("validTimeBoundaries with entity windows", () => {
  it("emits an instant an entity opens or closes, not only an edge", () => {
    const boundaries = validTimeBoundaries(
      Float64Array.from([NaN]),
      Float64Array.from([NaN]),
      Float64Array.from([100, NaN]),
      Float64Array.from([NaN, 200]),
    );
    // 201 rather than 200: ``validTo`` is inclusive, so membership changes
    // one second after the bound.
    expect(boundaries).toEqual([100, 201]);
  });

  it("merges edge and entity instants into one sorted, deduplicated set", () => {
    const boundaries = validTimeBoundaries(
      Float64Array.from([100, 300]),
      Float64Array.from([NaN, NaN]),
      Float64Array.from([300]),
      Float64Array.from([NaN]),
    );
    expect(boundaries).toEqual([100, 300]);
  });
});
