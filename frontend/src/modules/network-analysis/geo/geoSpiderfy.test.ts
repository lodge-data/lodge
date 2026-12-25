import { describe, expect, it } from "vitest";

import {
  SPIDERFY_MAX_LEGS,
  createSpiderfyLayers,
  groupsInBounds,
  markMembers,
  placedMembers,
  placedPositionKeys,
  spiderfyStacks,
  spiderfiedMemberEntityIds,
  spiderfiedMemberIndices,
  spiderfyOffsetsPx,
  groundedSpiderfyGroups,
} from "./geoSpiderfy";
import type { TerrainGround } from "./useGeoTerrainElevations";
import type { GeoAssetMark } from "./geoAssetMarks";
import type { GeoScene } from "./geoScene";

function sceneWith(positions: [number, number][], hidden: number[] = []) {
  const nodePositions = new Float64Array(positions.length * 3);
  const nodeRadii = new Float32Array(positions.length);
  const nodeFillColors = new Uint8ClampedArray(positions.length * 4);
  positions.forEach(([lon, lat], index) => {
    nodePositions[index * 3] = lon;
    nodePositions[index * 3 + 1] = lat;
    nodeRadii[index] = hidden.includes(index) ? 0 : 4;
    nodeFillColors[index * 4] = 10 + index;
    nodeFillColors[index * 4 + 3] = 255;
  });
  return {
    nodeCount: positions.length,
    nodePositions,
    nodeRadii,
    nodeMarkRadii: Float32Array.from(nodeRadii),
    nodeFillColors,
    nodePlaced: new Uint8Array(positions.length).fill(1),
    getNodeId: (index: number) => `node-${index}`,
  } as unknown as GeoScene;
}

describe("coincidentGroups", () => {
  it("groups only stacks of two or more placed marks on one coordinate", () => {
    const scene = sceneWith([
      [-122.33, 47.6],
      [-122.33, 47.6],
      [-122.33, 47.6],
      [-71.06, 42.36],
      [10.0, 50.0],
    ]);
    const groups = spiderfyStacks(placedMembers(scene));
    expect(groups).toHaveLength(1);
    expect(groups[0].members.map((member) => member.nodeIndex)).toEqual([0, 1, 2]);
    expect(groups[0].members[1].entityId).toBe("node-1");
    // Hidden marks (baked radius 0) never fan out.
    const withHidden = sceneWith(
      [
        [-122.33, 47.6],
        [-122.33, 47.6],
        [-122.33, 47.6],
      ],
      [2],
    );
    expect(
      spiderfyStacks(placedMembers(withHidden))[0].members.map((member) => member.nodeIndex),
    ).toEqual([0, 1]);
    expect(groups[0].anchor[0]).toBeCloseTo(-122.33);
    // The scene walk is cached per scene identity.
    expect(placedMembers(scene)).toBe(placedMembers(scene));
    expect(placedPositionKeys(scene).get("node-3")).toBe("-71.060,42.360");
  });
});

describe("groupsInBounds", () => {
  it("keeps only anchors inside the viewport box", () => {
    const groups = [
      { members: [], anchor: [-122.3, 47.6] as [number, number] },
      { members: [], anchor: [10, 50] as [number, number] },
    ];
    expect(
      groupsInBounds(groups, {
        minLon: -130,
        maxLon: -100,
        minLat: 40,
        maxLat: 55,
      }),
    ).toEqual([groups[0]]);
  });
});

describe("spiderfyOffsetsPx", () => {
  it("rings small stacks at even spacing with no crossings", () => {
    const offsets = spiderfyOffsetsPx(8);
    const radii = offsets.map(([dx, dy]) => Math.hypot(dx, dy));
    for (const radius of radii) expect(radius).toBeCloseTo(radii[0]!, 6);
    // Even angular spacing: consecutive proxies a constant chord apart.
    const chord = Math.hypot(
      offsets[1]![0] - offsets[0]![0],
      offsets[1]![1] - offsets[0]![1],
    );
    for (let leg = 1; leg < 8; leg += 1) {
      const previous = offsets[leg - 1]!;
      const current = offsets[leg]!;
      expect(
        Math.hypot(current[0] - previous[0], current[1] - previous[1]),
      ).toBeCloseTo(chord, 6);
    }
  });

  it("walks larger stacks along an opening spiral, neighbours adjacent", () => {
    const offsets = spiderfyOffsetsPx(40);
    let previousRadius = 0;
    for (let leg = 0; leg < 40; leg += 1) {
      const [dx, dy] = offsets[leg]!;
      const radius = Math.hypot(dx, dy);
      // The spiral only opens outward.
      expect(radius).toBeGreaterThanOrEqual(previousRadius - 1e-6);
      previousRadius = radius;
      if (leg > 0) {
        const [px, py] = offsets[leg - 1]!;
        const step = Math.hypot(dx - px, dy - py);
        // Consecutive proxies stay near the target separation: the walk is
        // a path, not a sunflower scatter to opposite sides.
        expect(step).toBeGreaterThan(8);
        expect(step).toBeLessThan(34);
      }
    }
  });
});

const FLAT: TerrainGround = { terrain: false, reader: { queryTerrainElevation: () => 0 } };
const flatGround = (groups: ReturnType<typeof spiderfyStacks>) =>
  groundedSpiderfyGroups(groups, FLAT, 0, null);

describe("createSpiderfyLayers", () => {
  it("emits legs + clickable proxies and states the overflow instead of dropping it", () => {
    const many = Array.from(
      { length: SPIDERFY_MAX_LEGS + 7 },
      () => [-122.33, 47.6] as [number, number],
    );
    const scene = sceneWith(many);
    const clicked: string[] = [];
    const layers = createSpiderfyLayers({
      groups: flatGround(spiderfyStacks(placedMembers(scene))),
      zoom: 12,
      theme: "dark",
      idSuffix: "points",
      onSelectMember: (member) => clicked.push(member.entityId),
    });
    const ids = layers.map((layer) => layer.id);
    expect(ids).toEqual([
      "geo-spiderfy-legs-points",
      "geo-spiderfy-anchors-points",
      "geo-spiderfy-proxies-points",
      "geo-spiderfy-overflow-points",
    ]);
    const proxies = layers[2].props.data as { entityId: string }[];
    expect(proxies).toHaveLength(SPIDERFY_MAX_LEGS);
    // A proxy pick resolves like the mark it stands in for: by entity id.
    (layers[2].props.onClick as (info: { object: unknown }) => void)({
      object: proxies[3],
    });
    expect(clicked).toEqual(["node-3"]);
    const overflow = layers[3].props.data as { hidden: number }[];
    expect(overflow).toEqual([expect.objectContaining({ hidden: 7 })]);
  });

  it("returns nothing for an empty group list", () => {
    expect(
      createSpiderfyLayers({
        groups: [],
        zoom: 12,
        theme: "light",
        idSuffix: "points",
      }),
    ).toEqual([]);
  });

  it("places action rings on shown individual proxies, never the shared anchor", () => {
    const scene = sceneWith([[-122.33, 47.6], [-122.33, 47.6]]);
    const clicked: string[] = [];
    const layers = createSpiderfyLayers({
      groups: flatGround(spiderfyStacks(placedMembers(scene))),
      zoom: 12,
      theme: "dark",
      idSuffix: "points",
      actionableEntityIds: new Set(["node-1"]),
      onSelectMember: (member) => clicked.push(member.entityId),
    });
    const proxy = layers.find((layer) => layer.id === "geo-spiderfy-proxies-points")!;
    const ring = layers.find((layer) => layer.id === "geo-spiderfy-actions-points")!;
    const proxies = proxy.props.data as { entityId: string; position: number[]; anchor: number[] }[];
    const rings = ring.props.data as typeof proxies;
    expect(rings).toEqual([proxies[1]]);
    expect(rings[0].position).not.toEqual(rings[0].anchor);
    (ring.props.onClick as (info: { object: unknown }) => void)({ object: rings[0] });
    expect(clicked).toEqual(["node-1"]);
  });
});

describe("spiderfied member sets", () => {
  it("name exactly the shown members, leaving overflow stacked", () => {
    const many = Array.from(
      { length: SPIDERFY_MAX_LEGS + 7 },
      () => [-122.33, 47.6] as [number, number],
    );
    const scene = sceneWith(many);
    const groups = spiderfyStacks(placedMembers(scene));
    const indices = spiderfiedMemberIndices(groups);
    expect(indices.size).toBe(SPIDERFY_MAX_LEGS);
    const ids = spiderfiedMemberEntityIds(groups);
    expect(ids.size).toBe(SPIDERFY_MAX_LEGS);
    // Overflow members past the leg cap keep their stacked marks.
    expect(indices.has(SPIDERFY_MAX_LEGS)).toBe(false);
  });
});

describe("one fan for every mark", () => {
  const mark = (entityId: string, position: [number, number]): GeoAssetMark => ({
    entityId,
    entityName: entityId,
    entityType: "person",
    sourceKey: "native:x:y",
    position,
    atEpochSeconds: 0,
    ageSeconds: 0,
    stale: false,
    intervals: [{ fromEpochSeconds: 1_262_304_000, untilEpochSeconds: null }],
  });

  it("stacks a placed dot and a history mark on one coordinate together, with dates", () => {
    const scene = sceneWith([
      [-89.4, 43.07],
      [-71.06, 42.36],
    ]);
    const groups = spiderfyStacks([
      ...placedMembers(scene),
      ...markMembers([mark("ada", [-89.4, 43.07]), mark("cy", [10, 50])], () => [1, 2, 3, 255]),
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0].members.map((member) => member.entityId)).toEqual(["node-0", "ada"]);
    expect(groups[0].members[1].contextRows?.[0]).toMatch(/^Here /);
  });
});

describe("groundedSpiderfyGroups", () => {
  const groups = [
    {
      anchor: [-89.385, 43.074] as [number, number],
      members: [
        { entityId: "a", color: [1, 2, 3] as [number, number, number], nodeIndex: 0 },
        { entityId: "b", color: [4, 5, 6] as [number, number, number], nodeIndex: 1 },
      ],
    },
  ];
  const groundAt = (height: number | null): TerrainGround => ({
    terrain: true,
    reader: { queryTerrainElevation: () => height },
  });

  it("stands the whole fan on the ground under its anchor", () => {
    const grounded = groundedSpiderfyGroups(groups, groundAt(281), 0, null);
    const layers = createSpiderfyLayers({ groups: grounded, zoom: 17, theme: "dark", idSuffix: "points" });
    const proxies = layers.find((layer) => layer.id === "geo-spiderfy-proxies-points");
    const proxyData = proxies?.props.data as Array<{ position: number[]; anchor: number[] }>;
    expect(proxyData.map((d) => d.position[2])).toEqual([281, 281]);
    expect(proxyData[0].anchor).toEqual([-89.385, 43.074, 281]);
  });

  it("falls back to the camera plane while the mesh cannot answer", () => {
    expect(groundedSpiderfyGroups(groups, groundAt(null), 260, null)[0].anchor[2]).toBe(260);
  });

  it("keeps its identity when the ground did not move", () => {
    const first = groundedSpiderfyGroups(groups, groundAt(281), 0, null);
    expect(groundedSpiderfyGroups(groups, groundAt(281.1), 0, first)).toBe(first);
    expect(groundedSpiderfyGroups(groups, groundAt(300), 0, first)).not.toBe(first);
  });
});
