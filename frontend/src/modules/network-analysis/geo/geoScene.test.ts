import { describe, expect, it, vi } from "vitest";

import { NO_VALUE_COLOR, rampColorAt } from "@lodge-labs/gpu-graph";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { buildGeoClusterIndex } from "./geoClusters";
import type { GeoTrackPosition } from "./geoTracks";
import {
  buildGeoEmphasis,
  buildGeoFocusNodeData,
  buildGeoScene,
  isNodePlaced,
  geoNodeDataSuppressingEntityIds,
  GEO_NODE_RADIUS_MAX_PX,
  GEO_NODE_RADIUS_MIN_PX,
  type GeoScene,
  samePositionOverrides,
} from "./geoScene";
import {
  buildObjectStateColors,
  GEO_STATELESS_COLOR,
} from "./geoObjectStateColors";

/** A hidden node is drawn at radius zero rather than removed, so the buffers
 *  stay index-aligned with the packed graph. Counting non-zero radii is how
 *  visibility is observed now that the scene carries no stats block. */
function visibleNodeCount(scene: GeoScene): number {
  let visible = 0;
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if (scene.nodeRadii[index] > 0) visible += 1;
  }
  return visible;
}

function renderedEdgeCount(scene: GeoScene): number {
  return scene.visibleEdges.reduce<number>(
    (total, drawn) => total + (drawn === 1 ? 1 : 0),
    0,
  );
}

function scenegraph(): PackedNetworkBinaryGraph {
  const nodeX = new Float32Array([-89.4, -87.62, -83.05]);
  const nodeY = new Float32Array([43.07, 41.88, 42.33]);
  return {
    nodeCount: 3,
    edgeCount: 2,
    meta: {} as PackedNetworkBinaryGraph["meta"],
    entityTypes: ["facility", "supplier"],
    relationshipTypes: ["supplies"],
    interactionReady: true,
    coordinateSpace: "lnglat",
    metricMax: { pagerank: 1 },
    arrays: {
      nodeX,
      nodeY,
      // No elevation for any node, which is what a project whose ground has
      // never been sampled decodes to.
      nodeZ: new Float32Array(0),
      nodeXLow: new Float32Array(3),
      nodeYLow: new Float32Array(3),
      nodeDegree: new Uint8Array([2, 1, 1]),
      nodePagerank: new Float32Array([1, 0.5, 0]),
      nodeBetweenness: new Float32Array(3),
      nodeCommunity: new Int16Array(3),
      nodeLodRank: new Uint32Array([0, 1, 2]),
      nodeMentionCount: new Uint8Array([9, 1, 4]),
      nodeSourceDocumentCount: new Uint8Array(3),
      nodeColorCode: new Uint8Array(0),
      nodeColorValue: new Float32Array(0),
      nodeEntityTypeCode: new Uint8Array([0, 1, 0]),
      nodeValidFrom: new Float64Array(0),
      nodeValidTo: new Float64Array(0),
      edgeSourceIndex: new Uint32Array([0, 1]),
      edgeTargetIndex: new Uint32Array([1, 2]),
      edgeLodRank: new Uint32Array([0, 1]),
      edgeSourceCommunity: new Int16Array(2),
      edgeTargetCommunity: new Int16Array(2),
      edgeRelationshipTypeCode: new Uint8Array(2),
      edgeIntraCommunity: new Uint8Array(2),
      edgeValidFrom: new Float64Array(2),
      edgeValidTo: new Float64Array(2),
      edgeEvidenceClass: Uint8Array.from([1, 0]),
    },
    nodeIdAt: (index) => `node-${index}`,
    nodeIndexOf: (id) => {
      const match = /^node-(\d+)$/.exec(id);
      return match ? Number(match[1]) : undefined;
    },
    nodeLabelAt: (index) => `Node ${index}`,
    entityTypeAt: (index) => (index === 1 ? "supplier" : "facility"),
    edgeIdAt: (index) => String(index),
  };
}

describe("buildGeoScene", () => {
  it("uses declared type colors in the actual map scene", () => {
    const scene = buildGeoScene({
      graph: scenegraph(),
      entityTypeColors: new Map([["facility", "#1267ab"], ["supplier", "#e91e63"]]),
    });
    expect(Array.from(scene.nodeFillColors.slice(0, 3))).toEqual([18, 103, 171]);
    expect(Array.from(scene.nodeFillColors.slice(4, 7))).toEqual([233, 30, 99]);
  });

  it("places nodes at their true coordinates with no spacing applied", () => {
    const scene = buildGeoScene({ graph: scenegraph() });
    expect(scene.nodePositions).toBeInstanceOf(Float64Array);
    expect(scene.nodePositions[0]).toBeCloseTo(-89.4, 5);
    expect(scene.nodePositions[1]).toBeCloseTo(43.07, 5);
    expect(scene.nodePositions[3]).toBeCloseTo(-87.62, 5);
  });

  it("draws an entity where the history puts it at the instant, on the history's ground", () => {
    const nodeElevations = Float32Array.from([100, NaN, 300]);
    const scene = buildGeoScene({
      graph: scenegraph(),
      nodeElevations,
      positionOverrides: new Map<string, GeoTrackPosition>([
        ["node-1", [2.35, 48.85, 42]],
        ["not-in-graph", [0, 0]],
      ]),
    });
    expect(Array.from(scene.nodePositions.slice(3, 6))).toEqual([
      2.35, 48.85, 42,
    ]);
    expect(Array.from(scene.nodeElevationKnown)).toEqual([1, 1, 1]);
    // A position without a height keeps the stored placement's ground.
    const flat = buildGeoScene({
      graph: scenegraph(),
      nodeElevations: Float32Array.from([100, 200, 300]),
      positionOverrides: new Map<string, GeoTrackPosition>([
        ["node-1", [2.35, 48.85]],
      ]),
    });
    expect(Array.from(flat.nodePositions.slice(3, 6))).toEqual([
      2.35, 48.85, 200,
    ]);
    // The other nodes keep their stored placement.
    expect(scene.nodePositions[0]).toBeCloseTo(-89.4, 5);
    // The attribute buffer deck draws from is the same repositioned array.
    expect(scene.nodeAttributes.attributes.getPosition?.value).toBe(
      scene.nodePositions,
    );
  });

  it("recognises a playhead tick that moved nobody", () => {
    const a = new Map([["x", [1, 2] as [number, number]]]);
    expect(samePositionOverrides(a, new Map([["x", [1, 2]]]))).toBe(true);
    expect(samePositionOverrides(a, new Map([["x", [1, 3]]]))).toBe(false);
    expect(samePositionOverrides(a, new Map())).toBe(false);
  });

  it("uses client terrain samples to replace missing artifact elevations", () => {
    const nodeElevations = Float32Array.from([100, 200, 300]);
    const scene = buildGeoScene({ graph: scenegraph(), nodeElevations });
    expect([
      scene.nodePositions[2],
      scene.nodePositions[5],
      scene.nodePositions[8],
    ]).toEqual([100, 200, 300]);
    expect(Array.from(scene.nodeElevationKnown)).toEqual([1, 1, 1]);
  });

  it("draws every placed node at one size by default", () => {
    const scene = buildGeoScene({ graph: scenegraph() });
    expect(scene.nodeRadii[0]).toBe(scene.nodeRadii[1]);
    expect(scene.nodeRadii[1]).toBe(scene.nodeRadii[2]);
    expect(scene.nodeRadii[0]).toBeGreaterThanOrEqual(GEO_NODE_RADIUS_MIN_PX);
    expect(scene.nodeRadii[0]).toBeLessThanOrEqual(GEO_NODE_RADIUS_MAX_PX);
  });

  it("sizes by connections when asked", () => {
    const scene = buildGeoScene({ graph: scenegraph(), sizeMetric: "degree" });
    // Degrees 2, 1, 1: the hub is larger, the two leaves match.
    expect(scene.nodeRadii[0]).toBeGreaterThan(scene.nodeRadii[1]);
    expect(scene.nodeRadii[1]).toBe(scene.nodeRadii[2]);
  });

  it("keeps radii inside the pixel envelope so a hub cannot swallow a metro", () => {
    const scene = buildGeoScene({ graph: scenegraph(), sizeMetric: "pagerank" });
    for (let index = 0; index < scene.nodeCount; index += 1) {
      expect(scene.nodeRadii[index]).toBeGreaterThanOrEqual(
        GEO_NODE_RADIUS_MIN_PX,
      );
      expect(scene.nodeRadii[index]).toBeLessThanOrEqual(
        GEO_NODE_RADIUS_MAX_PX,
      );
    }
    expect(scene.nodeRadii[0]).toBeGreaterThan(scene.nodeRadii[2]);
  });

  it("drops edges whose endpoint is hidden instead of drawing them dangling", () => {
    const scene = buildGeoScene({
      graph: scenegraph(),
      hiddenIds: new Set(["node-1"]),
    });
    expect(Array.from(scene.visibleEdges)).toEqual([0, 0]);
    expect(visibleNodeCount(scene)).toBe(2);
    expect(renderedEdgeCount(scene)).toBe(0);
  });

  it("applies the mention floor to nodes and their edges together", () => {
    const scene = buildGeoScene({ graph: scenegraph(), minMentionCount: 5 });
    expect(visibleNodeCount(scene)).toBe(1);
    expect(renderedEdgeCount(scene)).toBe(0);
    expect(scene.nodeRadii[1]).toBe(0);
  });

  it("dims a node outside the spotlight without moving or hiding it", () => {
    const scene = buildGeoScene({
      graph: scenegraph(),
      spotlightKeys: new Set(["facility"]),
    });
    // Node 1 is a supplier: recessive alpha, but still drawn and still edged.
    expect(scene.nodeFillColors[1 * 4 + 3]).toBeLessThan(
      scene.nodeFillColors[0 * 4 + 3],
    );
    expect(scene.nodeRadii[1]).toBeGreaterThan(0);
    expect(Array.from(scene.visibleEdges)).toEqual([1, 1]);
  });
});

/**
 * Selection focus. The graph is a chain, node-0 -> node-1 -> node-2, so
 * selecting the middle node reaches both ends and selecting an end reaches
 * exactly one.
 */
describe("buildGeoEmphasis", () => {
  function emphasisFor(selectedIds: string[], graph = scenegraph()) {
    const scene = buildGeoScene({ graph });
    return {
      scene,
      emphasis: buildGeoEmphasis({
        graph,
        scene,
        selectedIds,
        visibleEdges: scene.visibleEdges,
      }),
    };
  }

  it("focuses the incident edges and the nodes at their far end", () => {
    const { emphasis } = emphasisFor(["node-0"]);
    expect(emphasis).not.toBeNull();
    // Only the edge the selection touches, and only its own neighbour.
    expect(Array.from(emphasis!.focusEdges)).toEqual([1, 0]);
    expect(Array.from(emphasis!.focusNodes)).toEqual([1, 2, 0]);
    expect(emphasis!.neighbourIds).toEqual(["node-1"]);
    expect(emphasis!.focusNodeCount).toBe(2);
  });

  it("takes the union of a multi-entity selection, as a region select returns", () => {
    const { emphasis } = emphasisFor(["node-0", "node-2"]);
    expect(Array.from(emphasis!.focusEdges)).toEqual([1, 1]);
    // node-1 is the neighbour of both; it is counted once.
    expect(emphasis!.neighbourIds).toEqual(["node-1"]);
    expect(emphasis!.focusNodeCount).toBe(3);
  });

  it("is null with nothing selected, so a cleared selection restores the scene", () => {
    const { emphasis } = emphasisFor([]);
    expect(emphasis).toBeNull();
  });

  it("ignores a selected entity the filters already removed from the map", () => {
    const graph = scenegraph();
    const scene = buildGeoScene({ graph, hiddenIds: new Set(["node-1"]) });
    const emphasis = buildGeoEmphasis({
      graph,
      scene,
      selectedIds: ["node-1"],
      visibleEdges: scene.visibleEdges,
    });
    expect(emphasis).toBeNull();
  });

  it("never focuses an edge the filters excluded", () => {
    const graph = scenegraph();
    const scene = buildGeoScene({ graph });
    const emphasis = buildGeoEmphasis({
      graph,
      scene,
      selectedIds: ["node-1"],
      // The relationship-type filter answers with its own mask.
      visibleEdges: Uint8Array.from([1, 0]),
    });
    expect(Array.from(emphasis!.focusEdges)).toEqual([1, 0]);
    expect(emphasis!.neighbourIds).toEqual(["node-0"]);
  });

  it("caps the neighbours it names, biggest first", () => {
    const { emphasis } = emphasisFor(["node-1"]);
    const capped = buildGeoEmphasis({
      graph: scenegraph(),
      scene: buildGeoScene({ graph: scenegraph() }),
      selectedIds: ["node-1"],
      visibleEdges: Uint8Array.from([1, 1]),
      neighbourLabelLimit: 1,
    });
    expect(emphasis!.neighbourIds).toEqual(["node-0", "node-2"]);
    expect(capped!.neighbourIds).toEqual(["node-0"]);
  });
});

describe("buildGeoFocusNodeData", () => {
  it("copies only the focused nodes, leaving the scene buffers untouched", () => {
    const graph = scenegraph();
    const scene = buildGeoScene({ graph });
    const emphasis = buildGeoEmphasis({
      graph,
      scene,
      selectedIds: ["node-0"],
      visibleEdges: scene.visibleEdges,
    });
    const data = buildGeoFocusNodeData(scene, emphasis!.focusNodes);
    expect(data.length).toBe(2);
    expect(data.attributes.getPosition.value.length).toBe(6);
    // Same coordinates, at the same precision, as the scene they came from.
    expect(data.attributes.getPosition.value[0]).toBeCloseTo(
      scene.nodePositions[0],
      9,
    );
    expect(data.attributes.getRadius.value[1]).toBe(scene.nodeRadii[1]);
    expect(scene.nodeFillColors[3]).toBeGreaterThan(0);
  });
});

describe("geoNodeDataSuppressingEntityIds", () => {
  it("removes the static mark while a trajectory owns the entity position", () => {
    const scene = buildGeoScene({ graph: scenegraph() });
    const data = geoNodeDataSuppressingEntityIds(
      scene,
      scene.nodeAttributes,
      new Set(["node-1"]),
    );

    expect(data.attributes.getRadius.value[0]).toBeGreaterThan(0);
    expect(data.attributes.getRadius.value[1]).toBe(0);
    expect(data.attributes.getLineWidth.value[1]).toBe(0);
    expect(scene.nodeRadii[1]).toBeGreaterThan(0);
  });
});

describe("buildGeoScene colour selection", () => {
  it("renders missing state as explicit neutral instead of retaining type", () => {
    const graph = scenegraph();
    const colors = buildObjectStateColors([
      {
        entity_type: "facility",
        state: "staged",
        display_name: "Staged",
        color: "#22c55e",
        palette_index: 0,
        undeclared: false,
        count: 1,
      },
    ]);
    const scene = buildGeoScene({
      graph,
      colorSelection: { kind: "object_state" },
      objectStates: {
        states: {
          "node-0": {
            entity_type: "facility",
            state: "staged",
            dwell_band: "steady",
          },
        },
        colors,
      },
    });
    expect(fillAt(scene, 0)).toEqual([34, 197, 94, 255]);
    expect(fillAt(scene, 1)).toEqual([...GEO_STATELESS_COLOR]);
  });
  function fillAt(scene: GeoScene, index: number): number[] {
    const offset = index * 4;
    return [
      scene.nodeFillColors[offset],
      scene.nodeFillColors[offset + 1],
      scene.nodeFillColors[offset + 2],
      scene.nodeFillColors[offset + 3],
    ];
  }

  function tiered(): PackedNetworkBinaryGraph {
    const graph = scenegraph();
    return {
      ...graph,
      colorProperty: {
        key: "tier",
        kind: "categorical",
        values: ["prime", "tier-2"],
        counts: [1, 1],
        nullCount: 1,
        overflowValueCount: 0,
        overflowBucketCount: 0,
      },
      arrays: {
        ...graph.arrays,
        nodeColorCode: new Uint8Array([1, 2, 0]),
      },
    };
  }

  it("colours by a packed categorical property instead of entity type", () => {
    const byType = buildGeoScene({ graph: tiered() });
    const byTier = buildGeoScene({
      graph: tiered(),
      colorSelection: { kind: "property", key: "tier" },
    });

    // Nodes 0 and 2 share an entity type but not a tier, so the two
    // colourings have to disagree about them.
    expect(fillAt(byType, 0)).toEqual(fillAt(byType, 2));
    expect(fillAt(byTier, 0)).not.toEqual(fillAt(byTier, 2));
    expect(fillAt(byTier, 2)).toEqual([...NO_VALUE_COLOR]);
  });

  it("falls back to entity type when the artifact lacks the property", () => {
    const fallback = buildGeoScene({
      graph: scenegraph(),
      colorSelection: { kind: "property", key: "tier" },
    });
    const byType = buildGeoScene({ graph: scenegraph() });

    expect(fillAt(fallback, 0)).toEqual(fillAt(byType, 0));
    expect(fillAt(fallback, 1)).toEqual(fillAt(byType, 1));
  });

  it("ramps a numeric property and keeps unset values off the ramp", () => {
    const graph = scenegraph();
    const scene = buildGeoScene({
      graph: {
        ...graph,
        colorProperty: {
          key: "capacity_units",
          kind: "numeric",
          min: 0,
          max: 100,
          nullCount: 1,
        },
        arrays: {
          ...graph.arrays,
          nodeColorValue: new Float32Array([0, 100, Number.NaN]),
        },
      },
      colorSelection: { kind: "property", key: "capacity_units" },
    });

    expect(fillAt(scene, 0)).toEqual(rampColorAt(0));
    expect(fillAt(scene, 1)).toEqual(rampColorAt(1));
    expect(fillAt(scene, 2)).toEqual([...NO_VALUE_COLOR]);
  });
});

describe("buildGeoScene valid time", () => {
  // Node 0 -[e0: valid 2020..2021]- node 1 -[e1: untimed]- node 2.
  function timedGraph(): PackedNetworkBinaryGraph {
    const graph = scenegraph();
    graph.arrays.edgeValidFrom = Float64Array.from([1_577_836_800, NaN]);
    graph.arrays.edgeValidTo = Float64Array.from([1_609_459_200, NaN]);
    return graph;
  }

  it("hides a node whose every timed relationship excludes the instant", () => {
    // 2024: edge 0's window (2020..2021) excludes it. Node 0's only claim is
    // that edge, so node 0 was not part of the picture then. Node 1 also
    // rides edge 0 but carries the untimed edge 1 too... untimed edges make
    // no claim, so node 1 is hidden by the same rule -- its one CLAIM is out
    // of window -- while node 2, claim-free, stays.
    const scene = buildGeoScene({
      graph: timedGraph(),
      asOfEpochSeconds: 1_704_067_200,
    });
    expect(scene.nodeRadii[0]).toBe(0);
    expect(scene.nodeRadii[1]).toBe(0);
    expect(scene.nodeRadii[2]).toBeGreaterThan(0);
    expect(renderedEdgeCount(scene)).toBe(0);
  });

  it("hides an entity outside its OWN window even when an edge still holds", () => {
    // The alert expired at the end of 2021. Edge 1 is untimed and still
    // points at node 2, which used to be enough to keep node 2 drawn: an
    // entity's own window is the direct statement and outranks that.
    const graph = timedGraph();
    graph.arrays.nodeValidFrom = Float64Array.from([NaN, NaN, 1_577_836_800]);
    graph.arrays.nodeValidTo = Float64Array.from([NaN, NaN, 1_609_459_200]);
    const scene = buildGeoScene({
      graph,
      asOfEpochSeconds: 1_704_067_200,
    });
    expect(scene.nodeRadii[2]).toBe(0);
    expect(renderedEdgeCount(scene)).toBe(0);
  });

  it("shows an entity inside its own window although every edge has lapsed", () => {
    // Node 0's only relationship claim (edge 0) is out of window at this
    // instant, which alone would hide it. Its own window says it held, so it
    // is drawn; the lapsed edge still is not.
    const graph = timedGraph();
    graph.arrays.nodeValidFrom = Float64Array.from([1_672_531_200, NaN, NaN]);
    graph.arrays.nodeValidTo = Float64Array.from([NaN, NaN, NaN]);
    const scene = buildGeoScene({
      graph,
      asOfEpochSeconds: 1_704_067_200,
    });
    expect(scene.nodeRadii[0]).toBeGreaterThan(0);
    expect(renderedEdgeCount(scene)).toBe(0);
  });

  it("leaves an entity with no window of its own to the edge derivation", () => {
    // Only node 2 declares a window, and it is open. Nodes 0 and 1 keep the
    // behaviour they had before entities carried windows at all.
    const graph = timedGraph();
    graph.arrays.nodeValidFrom = Float64Array.from([NaN, NaN, 1_577_836_800]);
    graph.arrays.nodeValidTo = Float64Array.from([NaN, NaN, NaN]);
    const scene = buildGeoScene({
      graph,
      asOfEpochSeconds: 1_704_067_200,
    });
    expect(scene.nodeRadii[0]).toBe(0);
    expect(scene.nodeRadii[1]).toBe(0);
    expect(scene.nodeRadii[2]).toBeGreaterThan(0);
  });

  it("shows the roster as it was when the instant is inside the window", () => {
    const scene = buildGeoScene({
      graph: timedGraph(),
      asOfEpochSeconds: 1_590_000_000,
    });
    expect(visibleNodeCount(scene)).toBe(3);
    expect(renderedEdgeCount(scene)).toBe(2);
  });

  it("drops a stale edge between two nodes that stay visible", () => {
    // Give node 0 a second, currently-valid claim so both endpoints of the
    // stale edge remain visible; the stale edge itself must still not draw.
    const graph = timedGraph();
    graph.edgeCount = 3;
    graph.arrays.edgeSourceIndex = new Uint32Array([0, 1, 0]);
    graph.arrays.edgeTargetIndex = new Uint32Array([1, 2, 2]);
    graph.arrays.edgeLodRank = new Uint32Array(3);
    graph.arrays.edgeSourceCommunity = new Int16Array(3);
    graph.arrays.edgeTargetCommunity = new Int16Array(3);
    graph.arrays.edgeRelationshipTypeCode = new Uint8Array(3);
    graph.arrays.edgeIntraCommunity = new Uint8Array(3);
    graph.arrays.edgeEvidenceClass = new Uint8Array(3);
    graph.arrays.edgeValidFrom = Float64Array.from([
      1_577_836_800,
      NaN,
      1_672_531_200,
    ]);
    graph.arrays.edgeValidTo = Float64Array.from([1_609_459_200, NaN, NaN]);
    const scene = buildGeoScene({
      graph,
      asOfEpochSeconds: 1_704_067_200,
    });
    // Node 0 valid through edge 2; node 1's only claim (edge 0) is stale, so
    // node 1 hides and its untimed edge follows through the endpoint rule.
    expect(scene.nodeRadii[0]).toBeGreaterThan(0);
    expect(scene.nodeRadii[1]).toBe(0);
    expect(scene.nodeRadii[2]).toBeGreaterThan(0);
    expect(Array.from(scene.visibleEdges)).toEqual([0, 0, 1]);
  });

  it("asks the all-time question when the instant is null", () => {
    const scene = buildGeoScene({
      graph: timedGraph(),
      asOfEpochSeconds: null,
    });
    expect(visibleNodeCount(scene)).toBe(3);
    expect(renderedEdgeCount(scene)).toBe(2);
  });
});

describe("mark suppression", () => {
  // A suppressed node is one something else on the map already stands for:
  // the country a choropleth is colouring, the point a bubble is grouping.
  // It must stay PRESENT -- counted, clusterable, region-anchoring -- and
  // merely paint no dot of its own. Hiding would do the wrong thing on every
  // one of those counts, which is why this is a separate channel.

  it("keeps a suppressed node present while drawing no dot for it", () => {
    const scene = buildGeoScene({
      graph: scenegraph(),
      markSuppressedIds: new Set(["node-1"]),
    });
    expect(scene.nodeRadii[1]).toBeGreaterThan(0);
    expect(isNodePlaced(scene, 1)).toBe(true);
    expect(scene.nodeMarkRadii[1]).toBe(0);
    // The disc layer draws from the MARK radii.
    expect(scene.nodeAttributes.attributes.getRadius.value[1]).toBe(0);
  });

  it("leaves every other node drawn exactly as before", () => {
    const plain = buildGeoScene({ graph: scenegraph() });
    const suppressed = buildGeoScene({
      graph: scenegraph(),
      markSuppressedIds: new Set(["node-1"]),
    });
    for (const index of [0, 2]) {
      expect(suppressed.nodeMarkRadii[index]).toBe(plain.nodeMarkRadii[index]);
      expect(suppressed.nodeMarkRadii[index]).toBe(suppressed.nodeRadii[index]);
      expect(suppressed.nodeMarkRadii[index]).toBeGreaterThan(0);
    }
  });

  it("suppresses by type, keeping every held node present", () => {
    // The shape hold names types, not ids: no ids are known until the shapes
    // answer, and an id set per held node would be the whole map.
    const scene = buildGeoScene({
      graph: scenegraph(),
      markSuppressedTypes: (entityType) => entityType === "facility",
    });
    expect(scene.nodeMarkRadii[0]).toBe(0);
    expect(scene.nodeMarkRadii[2]).toBe(0);
    expect(scene.nodeMarkRadii[1]).toBe(scene.nodeRadii[1]);
    expect(scene.nodeRadii[0]).toBeGreaterThan(0);
    expect(isNodePlaced(scene, 0)).toBe(true);
  });

  it("asks the type predicate once per type, not once per node", () => {
    const predicate = vi.fn((entityType: string) => entityType === "facility");
    buildGeoScene({ graph: scenegraph(), markSuppressedTypes: predicate });
    expect(predicate).toHaveBeenCalledTimes(2);
  });

  it("mirrors presence when nothing is suppressed", () => {
    const scene = buildGeoScene({ graph: scenegraph() });
    expect([...scene.nodeMarkRadii]).toEqual([...scene.nodeRadii]);
  });

  it("is still absent when hidden, whatever suppression says", () => {
    const scene = buildGeoScene({
      graph: scenegraph(),
      hiddenIds: new Set(["node-1"]),
      markSuppressedIds: new Set(["node-1"]),
    });
    expect(scene.nodeRadii[1]).toBe(0);
    expect(scene.nodeMarkRadii[1]).toBe(0);
    expect(isNodePlaced(scene, 1)).toBe(false);
  });

  it("still clusters a suppressed node, because it is still there", () => {
    // The regression this exists to prevent: suppress a type's dots so a
    // bubble can replace them, and a placement-based index must still find
    // the nodes to bubble. Suppression is not hiding.
    const scene = buildGeoScene({
      graph: scenegraph(),
      markSuppressedIds: new Set(["node-1"]),
    });
    // The PLACEMENT-based path, deliberately: with a predicate the index walks
    // every node and would find node-1 even if suppression had wrongly hidden
    // it. Without one it asks placedNodeIndices, which is exactly the reader
    // that must still see a suppressed node.
    const index = buildGeoClusterIndex(scene);
    const all = index?.getClusters([-180, -90, 180, 90], 0) ?? [];
    const total = all.reduce(
      (sum, feature) => sum + ((feature.properties as { point_count?: number }).point_count ?? 1),
      0,
    );
    expect(total).toBe(3);
  });
});


describe("buildGeoScene colour at the playhead", () => {
  const fillAt = (scene: { nodeFillColors: Uint8ClampedArray }, index: number) =>
    Array.from(scene.nodeFillColors.slice(index * 4, index * 4 + 4));
  it("colours a node by the value it had at the playhead, and no-value when it had none", () => {
    const graph = scenegraph();
    const numeric = {
      ...graph,
      colorProperty: { key: "wind_speed", kind: "numeric" as const, min: 0, max: 100, nullCount: 0 },
      arrays: { ...graph.arrays, nodeColorValue: new Float32Array([100, 100, 100]) },
    };
    const selection = { kind: "property" as const, key: "wind_speed" };
    const latest = buildGeoScene({ graph: numeric, colorSelection: selection });
    const replay = buildGeoScene({
      graph: numeric,
      colorSelection: selection,
      // Yesterday: node-0 was calm, node-1 had no reading, node-2 unchanged.
      colorValueOverrides: new Map([
        ["node-0", 0],
        ["node-1", null],
      ]),
    });
    expect(fillAt(latest, 0)).toEqual(rampColorAt(1));
    expect(fillAt(replay, 0)).toEqual(rampColorAt(0));
    expect(fillAt(replay, 1)).toEqual([...NO_VALUE_COLOR]);
    expect(fillAt(replay, 2)).toEqual(fillAt(latest, 2));
  });
});
