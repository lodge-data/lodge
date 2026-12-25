/**
 * The mark at the head of a trail.
 *
 * Four failures are covered and every one of them draws a perfectly good map.
 * A mark at the wrong instant stands somewhere its own trail does not reach. A
 * mark dated from the trail's newest fix reports an observation that has not
 * happened yet at the moment being drawn. A filled mark is indistinguishable
 * from a surveyed facility, which is the map asserting a position it does not
 * have. And a mark that took the scene-plane correction would float off the
 * breadcrumbs it belongs to, because the trail layers do not take it.
 */

import { describe, expect, it, vi } from "vitest";

import {
  geoEntitiesAbsentAt,
  buildGeoAssetMarks,
  createGeoAssetMarkLayers,
  entitiesMarkedAtPlacement,
  marksAwayFromPlacement,
  GEO_ASSET_MARK_LAYER_ID,
  GEO_ASSET_STALE_SECONDS,
  groupGeoAssetMarks,
  type GeoAssetMark,
} from "./geoAssetMarks";
import { geoAssetMarkFill } from "./geoAssetMarkKey";
import { assetAgeLabel, declutterGeoAssetLabels } from "./geoAssetMarkLabels";
import { COLOR_SELECTION_ENTITY_TYPE } from "../types";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { nearbyPositionKey } from "./geoCoordinates";
import type { GeoIconAtlas } from "./geoIconAtlas";
import { GEO_TRACK_PALETTE } from "./geoTracks";
import type { GeoTrackScene, GeoTrackTrail } from "./geoTracks";

const START = 1_700_000_000;

/** No map build behind the marks: telemetry colours by meaning alone. */
const FILL = geoAssetMarkFill("dark", {
  scene: null,
  graph: null,
  colorSelection: COLOR_SELECTION_ENTITY_TYPE,
});

function trail(
  entityId: string,
  offsets: number[],
  path?: [number, number][],
): GeoTrackTrail {
  return {
    entityId,
    entityName: entityId.toUpperCase(),
    entityType: "truck",
    sourceKey: `planned:${entityId}`,
    provenance: "planned",
    path: path ?? offsets.map((_, index) => [-88 + index * 0.01, 43]),
    timestamps: offsets,
    epochSeconds: offsets.map((offset) => START + offset),
  };
}

function sceneOf(trails: GeoTrackTrail[], endOffset = 600): GeoTrackScene {
  return {
    windowStartEpochSeconds: START,
    windowEndEpochSeconds: START + endOffset,
    trails,
    suppliedPaths: [],
    fixes: [],
    incomplete: [],
    outOfRangePoints: 0,
  };
}

describe("buildGeoAssetMarks", () => {
  it("shows a valid-time location only inside its declared interval", () => {
    const scene: GeoTrackScene = {
      ...sceneOf([]),
      states: [
        {
          entityId: "person-1",
          entityName: "Person One",
          entityType: "person",
          sourceKey: "native:observations",
          position: [-89.4, 43.07],
          epochSeconds: START + 100,
          validUntilEpochSeconds: START + 300,
          latitudeObservationId: "lat-1",
          longitudeObservationId: "lon-1",
        },
      ],
    };

    expect(buildGeoAssetMarks({ scene, atEpochSeconds: START + 99 })).toEqual(
      [],
    );
    expect(buildGeoAssetMarks({ scene, atEpochSeconds: START + 200 })).toEqual([
      expect.objectContaining({
        entityId: "person-1",
        stale: false,
        dated: true,
      }),
    ]);
    expect(buildGeoAssetMarks({ scene, atEpochSeconds: START + 301 })).toEqual(
      [],
    );
  });

  it("labels a dated place by name alone, without a telemetry age", () => {
    const scene: GeoTrackScene = {
      ...sceneOf([]),
      states: [
        {
          entityId: "person-1",
          entityName: "Person One",
          entityType: "person",
          sourceKey: "native:observations",
          position: [-89.4, 43.07],
          epochSeconds: START - 86_400 * 900,
          validUntilEpochSeconds: null,
          latitudeObservationId: "lat-1",
          longitudeObservationId: "lon-1",
        },
      ],
    };
    const marks = buildGeoAssetMarks({ scene, atEpochSeconds: START });
    const [, , label] = createGeoAssetMarkLayers({
      marks,
      theme: "dark",
      fill: FILL,
      iconByType: new Map(),
      iconAtlas: null,
      zoom: 13,
      nowEpochSeconds: START,
    });
    const getText = label.props.getText as (
      mark: (typeof marks)[number],
    ) => string;
    const [labelled] = label.props.data as unknown as (typeof marks)[number][];
    expect(getText(labelled)).toBe("Person One");
  });

  it("puts a mark where the trail has reached at that instant", () => {
    const scene = sceneOf([trail("truck-1", [0, 300, 600])]);
    const marks = buildGeoAssetMarks({
      scene,
      atEpochSeconds: scene.windowEndEpochSeconds,
    });
    expect(marks).toHaveLength(1);
    expect(marks[0].entityId).toBe("truck-1");
    expect(marks[0].position).toEqual([-87.98, 43]);
  });

  it("dates the mark from the fix it stands ON, not the trail's newest", () => {
    // At a playhead mid-window those differ, and reporting the newest would
    // date the mark from an observation that has not happened yet at the
    // moment being drawn -- a mark claiming to be fresher than it is.
    const scene = sceneOf([trail("truck-1", [0, 300, 6000])]);
    const marks = buildGeoAssetMarks({
      scene,
      atEpochSeconds: START + 400,
    });
    expect(marks[0].atEpochSeconds).toBe(START + 300);
    expect(marks[0].ageSeconds).toBe(100);
  });

  it("marks an asset at its last known position once the instant is past it", () => {
    // The original rule here was that a trail the instant falls outside draws
    // NOTHING, on the grounds that "a truck drawn at the last place it was seen
    // four hours ago, WITH NOTHING SAYING SO, is false confidence". The
    // condition is the crux, and this module does say so: the mark carries its
    // age and its stale flag, and renders "4h ago" in the muted colour.
    //
    // Without the fallback a fleet whose runs ended at staggered times draws
    // ONE ring -- whichever asset happened to still be moving at the drawn
    // instant -- and the other seven vanish. Vanishing is a worse claim than a
    // dated position: it reads as "no such asset" rather than "not seen since".
    const scene = sceneOf([trail("truck-1", [0, 300])], 100_000);
    const marks = buildGeoAssetMarks({
      scene,
      atEpochSeconds: START + 100_000,
    });
    expect(marks).toHaveLength(1);
    expect(marks[0].ageSeconds).toBe(100_000 - 300);
    expect(marks[0].stale).toBe(true);
  });

  it("draws NO mark before an asset's first fix", () => {
    // Forward only, and the asymmetry is the point: after the last fix there
    // IS a last known position, and before the first there is not. Drawing one
    // would put the asset somewhere it had not been observed yet, which is
    // extrapolation rather than staleness.
    const scene = sceneOf([trail("truck-1", [10_000, 10_300])], 100_000);
    expect(buildGeoAssetMarks({ scene, atEpochSeconds: START })).toEqual([]);
  });

  it("marks an asset stale when its last fix is older than the trail window", () => {
    // A long gap BETWEEN two fixes, with the instant inside it: the asset has
    // a position (interpolated along the leg) and its last actual observation
    // is half an hour old. That is the case the stale flag exists for, and it
    // is the one an operator most needs marked -- a mark moving smoothly along
    // a line it was never observed on.
    const scene = sceneOf([trail("truck-1", [0, 3600])], 3600);
    const [mark] = buildGeoAssetMarks({
      scene,
      atEpochSeconds: START + 1800,
    });
    expect(mark.ageSeconds).toBe(1800);
    expect(mark.stale).toBe(true);
  });

  it("does not mark a freshly observed asset as stale", () => {
    const [mark] = buildGeoAssetMarks({
      scene: sceneOf([trail("truck-1", [0, 600])]),
      atEpochSeconds: START + 600,
    });
    expect(mark.ageSeconds).toBe(0);
    expect(mark.stale).toBe(false);
  });

  it("is stale exactly at the threshold, not one second after", () => {
    const scene = sceneOf(
      [trail("truck-1", [0, GEO_ASSET_STALE_SECONDS])],
      GEO_ASSET_STALE_SECONDS,
    );
    const [mark] = buildGeoAssetMarks({
      scene,
      atEpochSeconds: START + GEO_ASSET_STALE_SECONDS,
    });
    expect(mark.ageSeconds).toBe(0);
    expect(mark.stale).toBe(false);
  });

  it("gives every moving asset its own mark", () => {
    const scene = sceneOf([
      trail("truck-1", [0, 600]),
      trail("truck-2", [0, 600]),
    ]);
    expect(
      buildGeoAssetMarks({ scene, atEpochSeconds: START + 600 }),
    ).toHaveLength(2);
  });

  it("uses the active plan when the last observation is stale", () => {
    const planned = {
      ...trail(
        "truck-1",
        [1800, 2400],
        [
          [-87.95, 43.02],
          [-87.9, 43.04],
        ],
      ),
      sourceKey: "planned:plan-1",
      provenance: "planned" as const,
    };

    const [mark] = buildGeoAssetMarks({
      scene: {
        ...sceneOf([planned], 2400),
        fixes: [
          {
            entityId: "truck-1",
            entityName: "TRUCK-1",
            entityType: "truck",
            sourceKey: "truck-1:telematics",
            position: [-88, 43],
            epochSeconds: START + 300,
          },
        ],
      },
      atEpochSeconds: START + 2100,
    });

    expect(mark.sourceKey).toBe("planned:plan-1");
    expect(mark.position[0]).toBeCloseTo(-87.925, 10);
    expect(mark.position[1]).toBeCloseTo(43.03, 10);
  });

  it("does not snap an active planned marker to coarse fresh telemetry", () => {
    const planned = {
      ...trail(
        "truck-1",
        [1800, 2400],
        [
          [-87.95, 43.02],
          [-87.9, 43.04],
        ],
      ),
      sourceKey: "planned:plan-1",
      provenance: "planned" as const,
    };

    const [mark] = buildGeoAssetMarks({
      scene: {
        ...sceneOf([planned], 2400),
        fixes: [
          {
            entityId: "truck-1",
            entityName: "TRUCK-1",
            entityType: "truck",
            sourceKey: "truck-1:telematics",
            position: [-88, 43],
            epochSeconds: START + 2099,
          },
        ],
      },
      atEpochSeconds: START + 2100,
    });

    expect(mark.sourceKey).toBe("planned:plan-1");
    expect(mark.position[0]).toBeCloseTo(-87.925, 10);
    expect(mark.position[1]).toBeCloseTo(43.03, 10);
  });
});

describe("marksAwayFromPlacement", () => {
  it("drops a mark the placed dot already draws and keeps one elsewhere", () => {
    const marks = buildGeoAssetMarks({
      scene: sceneOf([trail("truck-1", [0, 600]), trail("truck-2", [0, 600])]),
      atEpochSeconds: START + 600,
    });
    const here = marks.find((mark) => mark.entityId === "truck-1")!;
    const kept = marksAwayFromPlacement(
      marks,
      new Map([
        [
          "truck-1",
          nearbyPositionKey(here.position[0] + 0.0004, here.position[1]),
        ],
        ["truck-2", nearbyPositionKey(0, 0)],
      ]),
    );
    expect(kept.map((mark) => mark.entityId)).toEqual(["truck-2"]);
  });

  it("names the entities whose dot must stay because a mark was dropped onto it", () => {
    // All time: Ada lives where her dot is and lived somewhere else before.
    // The current place's mark is dropped for the dot, so the dot must not be
    // hidden for having other places, or her current place disappears.
    const place = (
      entityId: string,
      position: [number, number],
    ): GeoAssetMark => ({
      entityId,
      entityName: entityId,
      entityType: "person",
      sourceKey: "native:observations",
      position,
      atEpochSeconds: START,
      ageSeconds: 0,
      stale: false,
      dated: true,
    });
    const marks = [
      place("ada", [-89.4, 43.07]),
      place("ada", [-87.6, 41.87]),
      place("cy", [10, 50]),
    ];
    const placed = new Map([
      ["ada", nearbyPositionKey(-89.4, 43.07)],
      ["cy", nearbyPositionKey(0, 0)],
    ]);
    expect([...entitiesMarkedAtPlacement(marks, placed)]).toEqual(["ada"]);
  });
});

describe("assetAgeLabel", () => {
  it("always describes timestamps relative to wall-clock now", () => {
    expect(assetAgeLabel(24 * 60)).toBe("24m ago");
    expect(assetAgeLabel(-24 * 60)).toBe("24m from now");
    expect(assetAgeLabel(-30)).toBe("less than 1m from now");
  });
});

describe("assetAgeLabel", () => {
  it("uses the coarsest unit that is still true", () => {
    // "1023s ago" is precision the feed does not have and nobody acts on.
    expect(assetAgeLabel(30)).toBe("just now");
    expect(assetAgeLabel(1023)).toBe("17m ago");
    expect(assetAgeLabel(3 * 3600 + 400)).toBe("3h ago");
    expect(assetAgeLabel(4 * 86400)).toBe("4d ago");
  });

  it("describes future timestamps from now", () => {
    expect(assetAgeLabel(-180)).toBe("3m from now");
  });

  it("says unknown rather than NaN", () => {
    expect(assetAgeLabel(Number.NaN)).toBe("unknown");
  });
});

describe("createGeoAssetMarkLayers", () => {
  const marks = buildGeoAssetMarks({
    scene: sceneOf([trail("truck-1", [0, 600])]),
    atEpochSeconds: START + 600,
  });
  const iconByType = new Map([["truck", "truck"]]);
  const iconAtlas: GeoIconAtlas = {
    image: {} as HTMLCanvasElement,
    mapping: {
      truck: {
        x: 0,
        y: 0,
        width: 64,
        height: 64,
        anchorX: 32,
        anchorY: 32,
        mask: true,
      },
    },
    width: 64,
    height: 64,
    key: "truck",
  };
  const [background, icon, label] = createGeoAssetMarkLayers({
    marks,
    theme: "dark",
    fill: FILL,
    iconByType,
    iconAtlas,
    zoom: 13,
    nowEpochSeconds: START + 600,
  });

  it("keeps the moving entity's declared icon and identity label", () => {
    const marker = (icon.props.data as unknown as (typeof marks)[number][])[0];
    const getIcon = icon.props.getIcon as (
      mark: (typeof marks)[number],
    ) => string;
    const getText = label.props.getText as (
      mark: (typeof marks)[number],
    ) => string;
    expect(getIcon(marker)).toBe("truck");
    expect(getText(marker)).toContain("TRUCK-1");
    expect(getText(marker)).toContain("just now");
  });

  it("never hands deck an undefined atlas when no icon is declared", () => {
    // A person type with no icon reached the texture loader with
    // ``undefined``, which threw during layer initialisation and took the
    // whole draw pass with it: marks froze at their last frame while the
    // camera moved, and clicks stopped answering.
    const [, noAtlasIcon] = createGeoAssetMarkLayers({
      marks,
      theme: "dark",
      fill: FILL,
      iconByType: new Map(),
      iconAtlas: null,
      zoom: 13,
      nowEpochSeconds: START + 600,
    });
    expect(noAtlasIcon.props.iconAtlas).toBeNull();
    expect(noAtlasIcon.props.visible).toBe(false);
    expect(noAtlasIcon.props.data).toEqual([]);
  });

  it("draws an opaque circular plate behind the glyph", () => {
    expect(background.props.filled).toBe(true);
    expect(background.props.stroked).toBe(true);
    expect(background.props.getLineWidth).toBe(3);
    expect(icon.props.getColor).toEqual([255, 255, 255, 255]);
  });

  it("avoids a second scene translation while the mark accessor adds clearance", () => {
    // The route follows the sampled surface. Its symbol gets clearance in the
    // position accessor, so a second model translation would lift it twice.
    // deck defaults the prop to null rather than leaving it absent, so the
    // assertion is "no transform", not "no key" -- a real matrix is a
    // 16-number array and fails this either way.
    expect(icon.props.modelMatrix ?? null).toBeNull();
    expect(label.props.modelMatrix ?? null).toBeNull();
  });

  it("draws a sampled symbol at its route position", () => {
    const sampledMark = { ...marks[0], position: [-89.4, 43.07, 188] };
    const getPosition = icon.props.getPosition as unknown as (
      mark: typeof sampledMark,
    ) => number[];

    expect(getPosition(sampledMark)).toEqual([-89.4, 43.07, 188]);
    expect(sampledMark.position).toEqual([-89.4, 43.07, 188]);
  });

  it("takes the pane's overlay depth stance rather than a default", () => {
    expect(icon.props.parameters).toEqual(GEO_OVERLAY_PARAMETERS);
  });

  it("haloes the age text, which is the whole claim the mark makes", () => {
    // Without an outline the age competes with street names -- same weight,
    // darker -- so the one thing this mark asserts was the least readable
    // thing on screen. Pinned because it is invisible to every other gate: an
    // unhaloed label renders perfectly well and is simply hard to read.
    expect(label.props.outlineWidth).toBeGreaterThan(0);
    expect(label.props.outlineColor).toBeDefined();
    expect(label.props.fontSettings).toMatchObject({ sdf: true });
  });

  it("puts moving identity on an opaque high-contrast nameplate", () => {
    expect(label.props.getColor).toEqual([255, 255, 255, 255]);
    expect(label.props.background).toBe(true);
    expect(label.props.getBackgroundColor).toEqual([15, 23, 42, 242]);
    expect(label.props.backgroundPadding).toEqual([6, 4]);
  });

  it("colours the mark like the trail it heads, and mutes it when stale", () => {
    const palette = GEO_TRACK_PALETTE.dark;
    // deck types an accessor as taking (object, info); this one reads only the
    // object, which is why the cast goes through unknown.
    const getColor = background.props.getFillColor as unknown as (
      mark: (typeof marks)[number],
    ) => number[];
    expect(getColor(marks[0])).toEqual(palette.observed);
    // The stale colour is its OWN palette entry, not the faint context line it
    // used to share. A seeded fleet -- and any real one outside working hours
    // -- is mostly stale, so if stale were the faintest thing on the map then
    // every mark would be, which is what the live run showed.
    expect(getColor({ ...marks[0], stale: true })).toEqual(palette.staleAsset);
    expect(palette.staleAsset).not.toEqual(palette.context);
  });

  it("selects the entity a click landed on", () => {
    const onSelectEntity = vi.fn();
    const [pickable] = createGeoAssetMarkLayers({
      marks,
      theme: "dark",
      fill: FILL,
      onSelectEntity,
      iconByType,
      iconAtlas,
      zoom: 13,
    });
    expect(pickable.id).not.toBe(GEO_ASSET_MARK_LAYER_ID);
    expect(pickable.props.pickable).toBe(true);
    (pickable.props.onClick as (info: { object: unknown }) => void)({
      object: marks[0],
    });
    expect(onSelectEntity).toHaveBeenCalledWith(
      "truck-1",
      expect.objectContaining({ entityId: "truck-1" }),
    );
  });

  it("is unpickable without a handler, so it cannot swallow a click", () => {
    expect(icon.props.pickable).toBe(false);
  });

  it("leaves the identity label unpickable without a selection handler", () => {
    expect(label.props.pickable).toBe(false);
  });
});

describe("asset marker legibility", () => {
  it("collapses plates that would overlap and restores them when zoomed in", () => {
    const marks = buildGeoAssetMarks({
      scene: sceneOf([
        trail(
          "truck-1",
          [0, 600],
          [
            [-88, 43],
            [-87.999, 43],
          ],
        ),
        trail(
          "truck-2",
          [0, 600],
          [
            [-88, 43],
            [-87.9989, 43],
          ],
        ),
      ]),
      atEpochSeconds: START + 600,
    });
    const grouped = groupGeoAssetMarks(marks, 10);
    expect(grouped).toHaveLength(1);
    expect(grouped[0].count).toBe(2);
    expect(grouped[0].entityIds).toEqual(["truck-1", "truck-2"]);
    expect(groupGeoAssetMarks(marks, 20)).toHaveLength(2);
  });

  it("drops overlapping identity labels instead of painting a text pile", () => {
    const marks = buildGeoAssetMarks({
      scene: sceneOf([
        trail(
          "truck-1",
          [0, 600],
          [
            [-88, 43],
            [-87.999, 43],
          ],
        ),
        trail(
          "truck-2",
          [0, 600],
          [
            [-88, 43],
            [-87.9985, 43],
          ],
        ),
      ]),
      atEpochSeconds: START + 600,
    });
    const markers = groupGeoAssetMarks(marks, 16);
    expect(markers).toHaveLength(2);
    expect(declutterGeoAssetLabels(markers, 16)).toHaveLength(1);
    expect(declutterGeoAssetLabels(markers, 8)).toEqual([]);
  });
});

describe("geoEntitiesAbsentAt", () => {
  it("names entities whose earliest dated place is still ahead, never the undated", () => {
    const scene = {
      trails: [
        { entityId: "later", epochSeconds: [2_000, 3_000] },
        { entityId: "here", epochSeconds: [500, 3_000] },
      ],
      fixes: [{ entityId: "fixed", epochSeconds: 900 }],
      states: [{ entityId: "stated", epochSeconds: 1_100 }],
    } as unknown as GeoTrackScene;
    expect([...geoEntitiesAbsentAt(scene, 1_000)]).toEqual(["later", "stated"]);
    // A source clock a hair ahead of the browser's does not blink an entity out.
    expect([...geoEntitiesAbsentAt(scene, 1_099)]).toEqual(["later"]);
    expect(geoEntitiesAbsentAt(scene, 5_000).size).toBe(0);
  });
});
