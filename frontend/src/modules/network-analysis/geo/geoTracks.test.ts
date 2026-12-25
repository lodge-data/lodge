/**
 * Trajectory rendering: the float32 trap, the provenance split, and playback.
 *
 * The two assertions that matter most here are not about pixels. One is that no
 * absolute epoch ever reaches a shader attribute, because the failure is silent
 * -- the map still animates, just in two-minute jumps. The other is that the
 * observed and supplied classes stay separate all the way to the legend,
 * because a viewer who cannot tell them apart reads a straight hop across a
 * lake as a route.
 */

import { describe, expect, it } from "vitest";

import {
  buildGeoTrackLayers,
  buildGeoTrackScene,
  elevateGeoTrackScene,
  geoTrackLegend,
  geoTrackPosition,
  GEO_TRACK_CONTEXT_LAYER_ID,
  GEO_TRACK_FIXES_LAYER_ID,
  GEO_TRACK_SUPPLIED_LAYER_ID,
  GEO_TRACK_TRAIL_LAYER_ID,
  GEO_TRACK_PALETTE,
  type GeoTrackTrail,
} from "./geoTracks";
import type { GeoTracksResult } from "./geoTracksApi";

const WINDOW_START = "2026-01-01T00:00:00Z";
const WINDOW_END = "2026-01-01T06:00:00Z";
const WINDOW_START_EPOCH = Date.parse(WINDOW_START) / 1000;

function result(overrides: Partial<GeoTracksResult> = {}): GeoTracksResult {
  return {
    entity_ids: ["truck-1"],
    start: WINDOW_START,
    end: WINDOW_END,
    granularity: "raw",
    entity_cap: 200,
    point_budget: 10000,
    provenances: ["observed", "supplied"],
    tracks: [
      {
        entity_id: "truck-1",
        entity_type: "truck",
        status: "ok",
        granularity: "raw",
        point_count: 3,
        point_budget: 10000,
        suggested_granularity: null,
        segments: [
          {
            datatable_id: "dt-1",
            identity_filter_key: "unit_id=41",
            out_of_range_points: 2,
            points: [
              ["2026-01-01T01:00:00Z", -89.4, 43.07],
              ["2026-01-01T02:00:00Z", -89.5, 43.08],
              ["2026-01-01T03:00:00Z", -89.6, 43.09],
            ],
            paths: [
              {
                provenance: "supplied",
                start: "2026-01-01T02:00:00Z",
                end: "2026-01-01T02:00:00Z",
                coordinates: [
                  [-89.4, 43.07],
                  [-89.45, 43.078],
                  [-89.5, 43.08],
                ],
              },
            ],
          },
        ],
      },
    ],
    ...overrides,
  };
}

function plannedResult(): GeoTracksResult {
  const payload = result();
  payload.tracks[0].planned_segments = [
    {
      plan_id: "plan-7",
      provider: "OSRM",
      points: [
        ["2026-01-01T01:00:00Z", -89.4, 43.07],
        ["2026-01-01T02:00:00Z", -89.45, 43.08],
        ["2026-01-01T03:00:00Z", -89.5, 43.09],
      ],
    },
  ];
  return payload;
}

describe("buildGeoTrackScene", () => {
  it("keeps native valid-time coordinates as states rather than routes", () => {
    const payload = result();
    payload.tracks[0].segments = [
      {
        datatable_id: null,
        source_kind: "native",
        source_id: "native-observations",
        identity_filter_key: "native-observations",
        out_of_range_points: 0,
        unpaired_points: 0,
        points: [],
        validity_points: [
          {
            valid_from: "2026-01-01T01:00:00Z",
            valid_to: "2026-01-01T03:00:00Z",
            observed_at: "2026-01-01T00:30:00Z",
            lon: -89.4,
            lat: 43.07,
            latitude_observation_id: "lat-1",
            longitude_observation_id: "lon-1",
            latitude_evidence: "source row 17",
            longitude_evidence: "source row 17",
            source_locator: { row: 17 },
          },
        ],
        paths: [],
      },
    ];

    const scene = buildGeoTrackScene(payload);

    expect(scene.trails).toEqual([]);
    expect(scene.fixes).toEqual([]);
    expect(scene.states).toEqual([
      expect.objectContaining({
        position: [-89.4, 43.07],
        epochSeconds: WINDOW_START_EPOCH + 3600,
        validUntilEpochSeconds: WINDOW_START_EPOCH + 10800,
        latitudeObservationId: "lat-1",
        longitudeObservationId: "lon-1",
      }),
    ]);
  });

  it("makes every shader timestamp relative to the window start", () => {
    // The float32 trap. An absolute epoch (1.7e9) has ~128s of resolution in
    // the shader, which quantizes the replay into two-minute jumps while still
    // looking like a working animation.
    const scene = buildGeoTrackScene(plannedResult());
    expect(scene.trails[0].timestamps).toEqual([3600, 7200, 10800]);
    for (const stamp of scene.trails[0].timestamps) {
      expect(stamp).toBeLessThan(1e6);
    }
    // Absolute instants survive OFF the GPU, for playback and tooltips.
    expect(scene.trails[0].epochSeconds[0]).toBe(WINDOW_START_EPOCH + 3600);
  });

  it("keeps supplied geometry beside breadcrumb points", () => {
    const scene = buildGeoTrackScene(result());
    expect(scene.trails).toHaveLength(0);
    expect(scene.fixes).toHaveLength(3);
    expect(scene.suppliedPaths).toHaveLength(1);
    expect(scene.suppliedPaths[0].provenance).toBe("supplied");
    // The supplied polyline has a vertex the pings do not, which is the whole
    // point: it is the road between two fixes, not a resampling of them.
    expect(scene.suppliedPaths[0].path).toContainEqual([-89.45, 43.078]);
  });

  it("never turns observation points into a line", () => {
    const scene = buildGeoTrackScene(result());
    expect(scene.trails).toEqual([]);
    expect(scene.fixes.map((fix) => fix.position)).toEqual([
      [-89.4, 43.07],
      [-89.5, 43.08],
      [-89.6, 43.09],
    ]);
  });

  it("orders observation fixes by time", () => {
    const payload = result();
    payload.tracks[0].segments[0].points = [
      ["2026-01-01T03:00:00Z", -89.6, 43.09],
      ["2026-01-01T01:00:00Z", -89.4, 43.07],
      ["2026-01-01T02:00:00Z", -89.5, 43.08],
    ];
    const scene = buildGeoTrackScene(payload);
    expect(scene.fixes.map((fix) => fix.epochSeconds)).toEqual([
      WINDOW_START_EPOCH + 3600,
      WINDOW_START_EPOCH + 7200,
      WINDOW_START_EPOCH + 10800,
    ]);
  });

  it("keeps two source records as separate fix sources", () => {
    const payload = result();
    payload.tracks[0].segments.push({
      datatable_id: "dt-1",
      identity_filter_key: "unit_id=42",
      out_of_range_points: 0,
      points: [
        ["2026-01-01T01:30:00Z", 12.4, 41.9],
        ["2026-01-01T02:30:00Z", 12.5, 41.95],
      ],
      paths: [],
    });
    const scene = buildGeoTrackScene(payload);
    expect(scene.trails).toHaveLength(0);
    expect([...new Set(scene.fixes.map((fix) => fix.sourceKey))]).toEqual([
      "dt-1:unit_id=41",
      "dt-1:unit_id=42",
    ]);
  });

  it("surfaces an over-budget entity instead of drawing it as motionless", () => {
    const payload = result();
    payload.tracks[0].status = "over_budget";
    payload.tracks[0].point_count = 250000;
    payload.tracks[0].suggested_granularity = "hour";
    payload.tracks[0].segments = [];
    const scene = buildGeoTrackScene(payload);
    expect(scene.trails).toHaveLength(0);
    expect(scene.incomplete).toEqual([
      {
        entityId: "truck-1",
        status: "over_budget",
        pointCount: 250000,
        suggestedGranularity: "hour",
      },
    ]);
  });

  it("carries the dropped-fix count so a dirty feed is visible", () => {
    expect(buildGeoTrackScene(result()).outOfRangePoints).toBe(2);
  });

  it("keeps a single fix without drawing a route", () => {
    const payload = result();
    payload.tracks[0].segments[0].points = [
      ["2026-01-01T01:00:00Z", -89.4, 43.07],
    ];
    expect(buildGeoTrackScene(payload).trails).toHaveLength(0);
    expect(buildGeoTrackScene(payload).fixes).toHaveLength(1);
  });

  it("animates an approved plan without mislabeling it as telemetry", () => {
    const payload = plannedResult();
    payload.tracks[0].status = "no_observations";
    payload.tracks[0].point_count = 0;
    payload.tracks[0].segments = [];

    const scene = buildGeoTrackScene(payload);
    expect(scene.trails).toHaveLength(1);
    expect(scene.trails[0].sourceKey).toBe("planned:plan-7");
    expect(scene.trails[0].provenance).toBe("planned");
    expect(scene.fixes).toHaveLength(0);
    expect(geoTrackLegend(scene, "dark").map((entry) => entry.id)).toEqual([
      "planned",
    ]);
  });
});

describe("elevateGeoTrackScene", () => {
  it("samples every route vertex and observation without changing the source scene", () => {
    const scene = buildGeoTrackScene(plannedResult());
    const elevated = elevateGeoTrackScene(
      scene,
      ([longitude, latitude]) => longitude + latitude,
    );

    expect(elevated.trails[0].path[0]).toEqual([
      scene.trails[0].path[0][0],
      scene.trails[0].path[0][1],
      scene.trails[0].path[0][0] + scene.trails[0].path[0][1],
    ]);
    expect(scene.trails[0].path[0]).toHaveLength(2);
  });
});

describe("buildGeoTrackLayers", () => {
  it("hands the trail a window-relative currentTime, never an epoch", () => {
    const scene = buildGeoTrackScene(plannedResult());
    const layers = buildGeoTrackLayers({
      scene,
      theme: "dark",
      atEpochSeconds: WINDOW_START_EPOCH + 5400,
    });
    // Indexed off the tuple rather than found by id: the tuple type is what
    // keeps ``currentTime`` reachable, and a find() collapses it to a union
    // where a regression would only show up as a type error, not a failure.
    const trail = layers[3];
    expect(trail.id).toBe(GEO_TRACK_TRAIL_LAYER_ID);
    expect(trail.props.currentTime).toBe(5400);
  });

  it("draws road geometry and fixes in separate layers", () => {
    const scene = buildGeoTrackScene(plannedResult());
    const layers = buildGeoTrackLayers({
      scene,
      theme: "dark",
      atEpochSeconds: WINDOW_START_EPOCH,
    });
    expect(layers.map((layer) => layer.id)).toEqual([
      GEO_TRACK_CONTEXT_LAYER_ID,
      GEO_TRACK_SUPPLIED_LAYER_ID,
      GEO_TRACK_FIXES_LAYER_ID,
      GEO_TRACK_TRAIL_LAYER_ID,
    ]);
    expect(layers[2].props.pickable).toBe(true);
  });

  it("reuses the scene's arrays by reference across frames", () => {
    // deck.gl compares layer data BY REFERENCE. A fresh array per frame
    // re-uploads every buffer on every animation tick.
    const scene = buildGeoTrackScene(plannedResult());
    const first = buildGeoTrackLayers({
      scene,
      theme: "dark",
      atEpochSeconds: WINDOW_START_EPOCH,
    });
    const second = buildGeoTrackLayers({
      scene,
      theme: "dark",
      atEpochSeconds: WINDOW_START_EPOCH + 60,
    });
    for (let index = 0; index < first.length; index += 1) {
      expect(second[index].props.data).toBe(first[index].props.data);
    }
  });
});

describe("geoTrackPosition", () => {
  const trail = buildGeoTrackScene(plannedResult()).trails[0];

  it("interpolates along adjacent router vertices", () => {
    const at = geoTrackPosition(trail, WINDOW_START_EPOCH + 5400);
    expect(at).not.toBeNull();
    expect(at![0]).toBeCloseTo(-89.425, 10);
    expect(at![1]).toBeCloseTo(43.075, 10);
  });

  it("returns the endpoints exactly", () => {
    expect(geoTrackPosition(trail, WINDOW_START_EPOCH + 3600)).toEqual([
      -89.4, 43.07,
    ]);
    expect(geoTrackPosition(trail, WINDOW_START_EPOCH + 10800)).toEqual([
      -89.5, 43.09,
    ]);
  });

  it("returns null outside the trail's own span", () => {
    // Clamping to the last fix would show a truck parked somewhere it may have
    // left hours ago. An asset whose feed stopped has no later position.
    expect(geoTrackPosition(trail, WINDOW_START_EPOCH)).toBeNull();
    expect(geoTrackPosition(trail, WINDOW_START_EPOCH + 20000)).toBeNull();
  });

  it("does not extrapolate past the end of a track inside the window", () => {
    // The window runs to 06:00 but the feed stops at 03:00. The gap belongs to
    // the data, not to the window.
    const sceneEnd = WINDOW_START_EPOCH + 6 * 3600;
    expect(geoTrackPosition(trail, sceneEnd - 60)).toBeNull();
  });
});

describe("observed history trails", () => {
  it("draws them as faint context and never animates them", () => {
    const scene = buildGeoTrackScene(plannedResult());
    const observed: GeoTrackTrail = {
      ...scene.trails[0],
      sourceKey: "native:native-observations:native-observations",
      provenance: "observed",
    };
    const withHistory = { ...scene, trails: [...scene.trails, observed] };
    const [context, , , trips] = buildGeoTrackLayers({
      scene: withHistory,
      theme: "dark",
      atEpochSeconds: WINDOW_START_EPOCH,
    });
    const getColor = context.props.getColor as unknown as (
      trail: GeoTrackTrail,
    ) => number[];
    expect(getColor(observed)).toEqual(GEO_TRACK_PALETTE.dark.context);
    expect(getColor(scene.trails[0])).toEqual(GEO_TRACK_PALETTE.dark.planned);
    expect(trips.props.data).toEqual([scene.trails[0]]);
    expect(
      geoTrackLegend(withHistory, "dark").map((entry) => entry.id),
    ).toEqual(["planned", "observed", "supplied"]);
  });
});

describe("geoTrackLegend", () => {
  it("names only line classes backed by geometry", () => {
    const entries = geoTrackLegend(buildGeoTrackScene(plannedResult()), "dark");
    expect(entries.map((entry) => entry.id)).toEqual(["planned", "supplied"]);
    expect(entries.every((entry) => entry.shapeLabel.includes("Solid"))).toBe(
      true,
    );
  });

  it("omits a class with nothing on screen", () => {
    // Breadcrumb points are not a line class and therefore get no line legend.
    const payload = result();
    payload.tracks[0].segments[0].paths = [];
    const entries = geoTrackLegend(buildGeoTrackScene(payload), "light");
    expect(entries).toEqual([]);
  });

  it("states a palette for both themes", () => {
    const scene = buildGeoTrackScene(plannedResult());
    expect(geoTrackLegend(scene, "dark")[0].color).not.toEqual(
      geoTrackLegend(scene, "light")[0].color,
    );
  });
});
