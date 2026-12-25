import { describe, expect, it } from "vitest";

import {
  GEO_HISTORY_SPARSE_PLACE_CAP,
  buildGeoHistory,
  formatGeoHistoryInterval,
} from "./geoHistory";
import type { GeoTrackFix, GeoTrackScene, GeoTrackState } from "./geoTracks";

const T2010 = 1_262_304_000;
const T2017 = 1_514_678_400;
const T2022 = 1_640_995_200;
const T2024 = 1_704_067_200;
const T2026 = 1_767_225_600;
const WINDOW_END = 1_788_393_600;

const MADISON: [number, number] = [-89.38524627685531, 43.07392501831055];
const CHICAGO: [number, number] = [-87.6244212, 41.8755616];

function state(
  entityId: string,
  position: [number, number],
  from: number,
  until: number | null,
): GeoTrackState {
  return {
    entityId,
    entityName: entityId.toUpperCase(),
    entityType: "person",
    sourceKey: "native:native-observations:native-observations",
    position,
    epochSeconds: from,
    validUntilEpochSeconds: until,
    latitudeObservationId: `${entityId}-lat-${from}`,
    longitudeObservationId: `${entityId}-lon-${from}`,
  };
}

function fix(entityId: string, position: [number, number], at: number): GeoTrackFix {
  return {
    entityId,
    entityName: entityId.toUpperCase(),
    entityType: "truck",
    sourceKey: "dt-1:unit_id=41",
    position,
    epochSeconds: at,
  };
}

function sceneOf(parts: Partial<GeoTrackScene>): GeoTrackScene {
  return {
    windowStartEpochSeconds: T2010,
    windowEndEpochSeconds: WINDOW_END,
    trails: [],
    suppliedPaths: [],
    fixes: [],
    incomplete: [],
    outOfRangePoints: 0,
    ...parts,
  };
}

describe("buildGeoHistory", () => {
  it("draws one mark per place with every visit's dates, joined in move order", () => {
    // Madison 2010-2017, Chicago 2022-2023, back to Madison since 2026.
    const history = buildGeoHistory(
      sceneOf({
        states: [
          state("ada", MADISON, T2010, T2017),
          state("ada", CHICAGO, T2022, T2024),
          // Same city from a second geocode pass, a few more decimals.
          state("ada", [-89.385246, 43.073925], T2026, null),
        ],
      }),
    );
    expect(history.marks).toHaveLength(2);
    const madison = history.marks.find((mark) => mark.position[0] === MADISON[0]);
    const chicago = history.marks.find((mark) => mark.position[0] === CHICAGO[0]);
    expect(madison?.intervals).toEqual([
      { fromEpochSeconds: T2010, untilEpochSeconds: T2017 },
      { fromEpochSeconds: T2026, untilEpochSeconds: null },
    ]);
    expect(madison?.stale).toBe(false);
    expect(chicago?.stale).toBe(true);
    // Dated places, not telemetry: the current one is drawn as the person.
    expect(history.marks.every((mark) => mark.dated)).toBe(true);
    expect(chicago?.intervals).toEqual([
      { fromEpochSeconds: T2022, untilEpochSeconds: T2024 },
    ]);
    expect(history.trails).toHaveLength(1);
    expect(history.trails[0].provenance).toBe("observed");
    expect(history.trails[0].path).toEqual([MADISON, CHICAGO, [-89.385246, 43.073925]]);
    expect(history.trails[0].epochSeconds).toEqual([T2010, T2022, T2026]);
    expect(history.trails[0].timestamps[0]).toBe(0);
  });

  it("keeps a single place as a mark with no trail", () => {
    const history = buildGeoHistory(
      sceneOf({ states: [state("ada", MADISON, T2026, null)] }),
    );
    expect(history.marks).toHaveLength(1);
    expect(history.trails).toEqual([]);
  });

  it("draws dense telemetry as its trail plus first and last fix", () => {
    const fixes = Array.from({ length: GEO_HISTORY_SPARSE_PLACE_CAP + 1 }, (_, index) =>
      fix("truck-1", [-88 + index * 0.001, 43], T2026 + index * 30),
    );
    const history = buildGeoHistory(sceneOf({ fixes }));
    expect(history.marks).toHaveLength(2);
    expect(history.marks[0].position).toEqual(fixes[0].position);
    expect(history.marks[0].stale).toBe(true);
    expect(history.marks[1].position).toEqual(fixes[fixes.length - 1].position);
    expect(history.marks[1].stale).toBe(false);
    expect(history.marks.some((mark) => mark.dated)).toBe(false);
    expect(history.marks[1].intervals).toEqual([
      {
        fromEpochSeconds: fixes[fixes.length - 1].epochSeconds,
        untilEpochSeconds: fixes[fixes.length - 1].epochSeconds,
      },
    ]);
    expect(history.trails[0].path).toHaveLength(fixes.length);
  });

  it("keeps two sources on one entity apart", () => {
    const history = buildGeoHistory(
      sceneOf({
        states: [state("ada", MADISON, T2010, T2017)],
        fixes: [fix("ada", CHICAGO, T2022)],
      }),
    );
    expect(history.marks).toHaveLength(2);
    expect(history.trails).toEqual([]);
  });

  it("is empty for an empty scene", () => {
    expect(buildGeoHistory(sceneOf({}))).toEqual({ marks: [], trails: [] });
  });
});

describe("formatGeoHistoryInterval", () => {
  it("names open, closed, same-month and single-day intervals", () => {
    expect(
      formatGeoHistoryInterval({ fromEpochSeconds: T2026, untilEpochSeconds: null }),
    ).toMatch(/2026 – present$/);
    expect(
      formatGeoHistoryInterval({ fromEpochSeconds: T2010, untilEpochSeconds: T2017 }),
    ).toMatch(/2010 – .*2017$/);
    expect(
      formatGeoHistoryInterval({ fromEpochSeconds: T2026, untilEpochSeconds: T2026 + 3600 }),
    ).toMatch(/^\w+ 2026$/);
    expect(
      formatGeoHistoryInterval({ fromEpochSeconds: T2026, untilEpochSeconds: T2026 }),
    ).toMatch(/2026$/);
  });
});
