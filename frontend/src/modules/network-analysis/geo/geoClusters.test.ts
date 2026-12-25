import { describe, expect, it, vi } from "vitest";

import type { GeoScene } from "./geoScene";
import {
  buildGeoClusterIndex,
  geoCountText,
  geoClusterExpansion,
  geoClusterFill,
  geoClusterFrame,
  geoClusterRadiusPx,
  GEO_CLUSTER_MAX_RADIUS_PX,
  GEO_CLUSTER_MIN_RADIUS_PX,
  groundedClusters,
  clusterBubblesWanted,
  partitionStuckClusters,
  createGeoClusterLayers,
  GEO_CLUSTER_POINT_LAYER_ID,
} from "./geoClusters";
import type { TerrainGround } from "./useGeoTerrainElevations";

const WORLD = { minLon: -180, minLat: -85, maxLon: 180, maxLat: 85 };

/**
 * A scene of placed dots at the given coordinates.
 *
 * Built by hand rather than through ``buildGeoScene`` because the clustering
 * only ever reads positions and radii, and a packed-artifact fixture would tie
 * these cases to the artifact format they have nothing to do with.
 */
function sceneOf(
  points: Array<{ lon: number; lat: number; radius?: number }>,
): GeoScene {
  const nodeCount = points.length;
  const nodePositions = new Float64Array(nodeCount * 3);
  const nodeRadii = new Float32Array(nodeCount);
  points.forEach((point, index) => {
    nodePositions[index * 3] = point.lon;
    nodePositions[index * 3 + 1] = point.lat;
    nodeRadii[index] = point.radius ?? 4;
  });
  return {
    nodeCount,
    nodePositions,
    // No elevation: a project whose ground has never been sampled, which is
    // what an all-NaN artifact decodes to and is the ordinary state.
    nodeElevationKnown: new Uint8Array(0),
    elevationKnownCount: 0,
    nodeRadii,
    nodeMarkRadii: Float32Array.from(nodeRadii),
    nodeDegree: new Uint8Array(nodeCount),
    nodeFillColors: new Uint8ClampedArray(nodeCount * 4),
    nodeLineColors: new Uint8ClampedArray(nodeCount * 4),
    nodeLineWidths: new Float32Array(nodeCount),
    nodeAttributes: { length: nodeCount, attributes: {} },
    visibleEdges: new Uint8Array(0),
    getNodeId: (index) => `node-${index}`,
    getNodeIndexById: (id) => {
      const match = /^node-(\d+)$/.exec(id);
      return match ? Number(match[1]) : undefined;
    },
    getNodeLabel: (index) => `Node ${index}`,
    getNodeEntityType: () => "facility",
  };
}

/** Twelve facilities inside roughly one city block. */
function cityBlock(): GeoScene {
  return sceneOf(
    Array.from({ length: 12 }, (_, step) => ({
      lon: -87.62 + step * 0.0004,
      lat: 41.88 + step * 0.0004,
    })),
  );
}

describe("buildGeoClusterIndex", () => {
  it("indexes only the entities the pane is drawing", () => {
    // A node the filters hid is drawn at radius zero, and counting it inside a
    // bubble would make the bubble disagree with the filter panel above it.
    const scene = sceneOf([
      { lon: -87.62, lat: 41.88 },
      { lon: -87.621, lat: 41.881 },
      { lon: -87.622, lat: 41.882, radius: 0 },
    ]);
    const frame = geoClusterFrame(buildGeoClusterIndex(scene), WORLD, 1);
    const represented =
      frame.clusteredCount + frame.singletonIndices.length;
    expect(represented).toBe(2);
  });

  it("returns null when nothing is placed", () => {
    expect(buildGeoClusterIndex(sceneOf([{ lon: 0, lat: 0, radius: 0 }]))).toBe(
      null,
    );
  });
});

describe("geoClusterFrame", () => {
  it("collapses an overlapping block into one counted bubble", () => {
    const frame = geoClusterFrame(
      buildGeoClusterIndex(cityBlock()),
      WORLD,
      4,
    );
    expect(frame.bubbles).toHaveLength(1);
    expect(frame.bubbles[0]?.count).toBe(12);
    expect(frame.singletonIndices).toHaveLength(0);
  });

  it("accounts for every drawn entity, in bubbles or as itself", () => {
    // The count on a bubble is the pane's only statement about what it stopped
    // drawing, so aggregating may never lose an entity.
    const scene = sceneOf([
      ...Array.from({ length: 5 }, (_, step) => ({
        lon: -87.62 + step * 0.0004,
        lat: 41.88,
      })),
      { lon: 12.49, lat: 41.9 },
      { lon: 139.69, lat: 35.68 },
    ]);
    const frame = geoClusterFrame(buildGeoClusterIndex(scene), WORLD, 4);
    expect(frame.clusteredCount + frame.singletonIndices.length).toBe(7);
  });

  it("breaks the block apart as the camera zooms in", () => {
    const index = buildGeoClusterIndex(cityBlock());
    const wide = geoClusterFrame(index, WORLD, 4);
    const close = geoClusterFrame(index, WORLD, 18);
    expect(wide.bubbles).toHaveLength(1);
    expect(close.bubbles).toHaveLength(0);
    expect(close.singletonIndices).toHaveLength(12);
  });

  it("leaves an isolated entity as itself rather than as a bubble of one", () => {
    const frame = geoClusterFrame(
      buildGeoClusterIndex(
        sceneOf([
          { lon: -87.62, lat: 41.88 },
          { lon: 139.69, lat: 35.68 },
        ]),
      ),
      WORLD,
      4,
    );
    expect(frame.bubbles).toHaveLength(0);
    expect(frame.singletonIndices).toEqual([0, 1]);
  });

  it("carries the scene index, not the position, so the caller can name it", () => {
    const scene = sceneOf([
      { lon: 0, lat: 0, radius: 0 },
      { lon: 139.69, lat: 35.68 },
    ]);
    const frame = geoClusterFrame(buildGeoClusterIndex(scene), WORLD, 4);
    // Index 0 was hidden and never indexed; the surviving singleton has to
    // report its SCENE index, or every label and click would name the wrong
    // entity.
    expect(frame.singletonIndices).toEqual([1]);
  });

  it("is empty without an index instead of throwing", () => {
    expect(geoClusterFrame(null, WORLD, 4).bubbles).toHaveLength(0);
  });
});

describe("geoClusterExpansion", () => {
  it("answers with a deeper zoom than the one the bubble was seen at", () => {
    const index = buildGeoClusterIndex(cityBlock());
    const frame = geoClusterFrame(index, WORLD, 4);
    const clusterId = frame.bubbles[0]?.clusterId ?? -1;
    expect(geoClusterExpansion(index, clusterId)).toBeGreaterThan(4);
  });

  it("declines an id this index does not know rather than moving the camera", () => {
    // The artifact can reload between the click and the handler, which
    // renumbers every cluster.
    const index = buildGeoClusterIndex(cityBlock());
    expect(geoClusterExpansion(index, 999_999_999)).toBe(null);
    expect(geoClusterExpansion(null, 1)).toBe(null);
  });
});

describe("bubble encoding", () => {
  it("keeps every bubble inside the screen-radius envelope", () => {
    for (const count of [2, 50, 5_000, 10_000_000]) {
      const radius = geoClusterRadiusPx(count);
      expect(radius).toBeGreaterThanOrEqual(GEO_CLUSTER_MIN_RADIUS_PX);
      expect(radius).toBeLessThanOrEqual(GEO_CLUSTER_MAX_RADIUS_PX);
    }
  });

  it("grows with the count so a bigger bubble means more entities", () => {
    expect(geoClusterRadiusPx(1_000)).toBeGreaterThan(geoClusterRadiusPx(10));
  });

  it("scales against an absolute ceiling, not against what is on screen", () => {
    // Same count, same bubble, wherever the camera is. A scale relative to the
    // visible maximum would make size encode where the operator is looking.
    expect(geoClusterRadiusPx(500)).toBe(geoClusterRadiusPx(500));
    expect(geoClusterFill(500)).toEqual(geoClusterFill(500));
  });

  it("moves along the shared ramp with the count", () => {
    const low = geoClusterFill(10);
    const high = geoClusterFill(50_000);
    expect(low).not.toEqual(high);
    // The ramp ends in yellow, so a dense bubble is redder in nothing and
    // greener/brighter in every channel that carries the top of the scale.
    expect(high[1]).toBeGreaterThan(low[1]);
  });

  it("rounds a count that cannot fit inside the disc rather than truncating it", () => {
    // Through the shared compact formatter, so a cluster count localises like
    // every other compact count. The fraction digit is dropped only in the
    // band where the integer part is already two or three digits wide.
    expect(geoCountText(7)).toBe("7");
    expect(geoCountText(999)).toBe("999");
    expect(geoCountText(1_284)).toBe("1.3K");
    expect(geoCountText(48_120)).toBe("48K");
    expect(geoCountText(1_284_003)).toBe("1.3M");
  });
});

describe("groundedClusters", () => {
  const frame = {
    bubbles: [
      { clusterId: 1, position: [-105, 39] as [number, number], count: 4, radiusPx: 20, fill: [0, 0, 0, 255] as [number, number, number, number] },
      { clusterId: 2, position: [-104, 40] as [number, number], count: 2, radiusPx: 16, fill: [0, 0, 0, 255] as [number, number, number, number] },
    ],
    singletonIndices: [],
    clusteredCount: 6,
  };
  const groundAt = (height: number | null): TerrainGround => ({
    terrain: true,
    reader: { queryTerrainElevation: () => height },
  });

  it("puts every bubble on the drawn ground", () => {
    const grounded = groundedClusters(frame, groundAt(1600), 0, null);
    expect(grounded.bubbles.map((b) => b.position[2])).toEqual([1600, 1600]);
  });

  it("puts a bubble on the camera plane while the mesh cannot answer", () => {
    const grounded = groundedClusters(frame, groundAt(null), 1500, null);
    expect(grounded.bubbles[0].position).toEqual([-105, 39, 1500]);
  });

  it("returns the previous frame when the ground did not move", () => {
    const first = groundedClusters(frame, groundAt(1600), 0, null);
    expect(groundedClusters(frame, groundAt(1600.1), 0, first)).toBe(first);
    expect(groundedClusters(frame, groundAt(1700), 0, first)).not.toBe(first);
  });
});

describe("clusterBubblesWanted", () => {
  it("draws bubbles in clusters mode and, in points mode, only for types that declared them", () => {
    expect(clusterBubblesWanted("clusters", 0)).toBe(true);
    expect(clusterBubblesWanted("points", 0)).toBe(false);
    // A hazard layer declared render_as: cluster has its dots suppressed in
    // points mode; the bubbles must be built or it draws nothing.
    expect(clusterBubblesWanted("points", 2691)).toBe(true);
    expect(clusterBubblesWanted("heat", 2691)).toBe(true);
  });
});

describe("createGeoClusterLayers singletons", () => {
  it("selects the actual scene node when a singleton is clicked", () => {
    const scene = sceneOf([
      { lon: -122.8, lat: 38.8 },
      { lon: 10, lat: 10 },
    ]);
    const onSelectNode = vi.fn();
    const frame = { bubbles: [], singletonIndices: [1, 0], clusteredCount: 0 };
    const layer = createGeoClusterLayers({
      frame,
      scene,
      theme: "light",
      onSelectNode,
    })[0];
    (layer.props.onClick as (info: { index: number }) => void)({ index: 0 });
    expect(onSelectNode).toHaveBeenCalledWith(1);
  });
  it("draws a member that stands alone at its presence size even though its mark is suppressed", () => {
    const scene = sceneOf([
      { lon: -122.8, lat: 38.8, radius: 5 },
      { lon: 10, lat: 10, radius: 5 },
    ]);
    // Points mode suppresses a clustered type's dots; the bubble speaks for
    // them. Presence stays.
    scene.nodeMarkRadii.fill(0);
    const index = buildGeoClusterIndex(scene);
    const frame = geoClusterFrame(index, { minLon: -180, minLat: -85, maxLon: 180, maxLat: 85 }, 12);
    expect(frame.singletonIndices.length).toBe(2);
    const layers = createGeoClusterLayers({ frame, scene, theme: "light" });
    const points = layers.find((layer) => layer.id === GEO_CLUSTER_POINT_LAYER_ID);
    expect(points).toBeDefined();
    const radii = (points!.props.data as unknown as { attributes: { getRadius: { value: Float32Array } } }).attributes.getRadius.value;
    expect(Array.from(radii)).toEqual([5, 5]);
  });
});

describe("partitionStuckClusters", () => {
  it("hands back a bubble whose members share one coordinate, with those members", () => {
    // Five reports at one point and two dots far apart: the swarm never
    // splits, the pair does at some zoom and stays a bubble here.
    const scene = sceneOf([
      { lon: 158.65, lat: 53.02 },
      { lon: 158.65, lat: 53.02 },
      { lon: 158.65, lat: 53.02 },
      { lon: 158.65, lat: 53.02 },
      { lon: 158.65, lat: 53.02 },
      { lon: 10, lat: 10 },
      { lon: 10.0001, lat: 10 },
    ]);
    const index = buildGeoClusterIndex(scene);
    const frame = geoClusterFrame(index, WORLD, 12);
    expect(frame.bubbles).toHaveLength(2);
    const { frame: drawn, stuck } = partitionStuckClusters(index, frame);
    expect(stuck).toHaveLength(1);
    expect(stuck[0]?.position[0]).toBeCloseTo(158.65, 3);
    expect(stuck[0]?.position[1]).toBeCloseTo(53.02, 3);
    expect([...(stuck[0]?.nodeIndices ?? [])].sort()).toEqual([0, 1, 2, 3, 4]);
    expect(drawn.bubbles).toHaveLength(1);
    expect(drawn.bubbles[0]?.count).toBe(2);
    expect(drawn.clusteredCount).toBe(frame.clusteredCount - 5);
  });

  it("returns the same frame when every bubble can still open", () => {
    const scene = sceneOf([
      { lon: 10, lat: 10 },
      { lon: 10.0001, lat: 10 },
    ]);
    const index = buildGeoClusterIndex(scene);
    const frame = geoClusterFrame(index, WORLD, 12);
    const result = partitionStuckClusters(index, frame);
    expect(result.frame).toBe(frame);
    expect(result.stuck).toEqual([]);
  });

  it("is a no-op without an index", () => {
    const frame = geoClusterFrame(null, WORLD, 12);
    expect(partitionStuckClusters(null, frame)).toEqual({ frame, stuck: [] });
  });
});
