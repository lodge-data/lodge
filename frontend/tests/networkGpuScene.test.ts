import { describe, expect, it } from "vitest";

import { gpuEdgeLodLimitForZoom, parseCssColor } from "@lodge-labs/gpu-graph";
import {
  buildGpuNetworkScene,
  canUseGpuNetworkCanvas,
  chooseNetworkCanvasRenderer,
  clampGpuGraphSpacingScale,
  nodeGpuPosition,
  pinGraphNodePosition,
  unscaleGpuGraphPosition,
} from "../src/modules/network-analysis/network-gpu-scene";
import type {
  GraphEdge,
  GraphNode,
} from "../src/modules/network-analysis/types";

function node(
  overrides: Partial<GraphNode> & Pick<GraphNode, "id">,
): GraphNode {
  return {
    id: overrides.id,
    label: overrides.label ?? overrides.id,
    entity_type: overrides.entity_type ?? "thing",
    properties: {},
    mention_count: 0,
    source_document_count: 0,
    metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 0 },
    x: 0,
    y: 0,
    val: 4,
    color: "#6366f1",
    ...overrides,
  };
}

describe("network GPU scene helpers", () => {
  it("requires explicit coordinates and circle-compatible shape mode", () => {
    const positioned = [node({ id: "a", x: 1, y: 2 })];
    const unpositioned = [node({ id: "a", x: undefined, y: undefined })];

    expect(canUseGpuNetworkCanvas(positioned, "none")).toBe(true);
    expect(canUseGpuNetworkCanvas(positioned, "entity_type")).toBe(false);
    expect(canUseGpuNetworkCanvas(unpositioned, "none")).toBe(false);
    expect(chooseNetworkCanvasRenderer("gpu", positioned, "none")).toBe("gpu");
    expect(chooseNetworkCanvasRenderer("gpu", unpositioned, "none")).toBe(
      "force",
    );
    expect(chooseNetworkCanvasRenderer(undefined, positioned, "none")).toBe(
      "force",
    );
  });

  it("prefers pinned force coordinates when present", () => {
    expect(
      nodeGpuPosition(node({ id: "a", x: 1, y: 2, fx: 3, fy: 4 })),
    ).toEqual([3, 4]);
  });

  it("pins graph node coordinates for GPU dragging", () => {
    const dragged = node({ id: "a", x: 1, y: 2 });
    pinGraphNodePosition(dragged, [10, 20]);
    expect(dragged.x).toBe(10);
    expect(dragged.y).toBe(20);
    expect(dragged.fx).toBe(10);
    expect(dragged.fy).toBe(20);
    expect(nodeGpuPosition(dragged)).toEqual([10, 20]);
  });

  it("filters hidden nodes and drops attached edges", () => {
    const hiddenIds = new Set(["b"]);
    const scene = buildGpuNetworkScene({
      nodes: [node({ id: "a", x: 1, y: 1 }), node({ id: "b", x: 2, y: 2 })],
      edges: [
        { id: "ab", source: "a", target: "b", relationship_type: "edge" },
      ],
      highlightedPath: [],
      selectedNodeId: null,
      hiddenIds,
      includeAllLabels: true,
    });

    expect(scene.nodes.map((n) => n.id)).toEqual(["a"]);
    expect(scene.edges).toEqual([]);
    expect(scene.labels.map((label) => label.id)).toEqual(["a"]);
  });

  it("keeps highlighted path styling and labels independent of all-label mode", () => {
    const edges: GraphEdge[] = [
      { id: "ab", source: "a", target: "b", relationship_type: "edge" },
      { id: "bc", source: "b", target: "c", relationship_type: "edge" },
      { id: "ac", source: "a", target: "c", relationship_type: "edge" },
    ];
    const scene = buildGpuNetworkScene({
      nodes: [
        node({ id: "a", x: 1, y: 1 }),
        node({ id: "b", x: 2, y: 2 }),
        node({ id: "c", x: 3, y: 3 }),
      ],
      edges,
      highlightedPath: ["a", "b", "c"],
      selectedNodeId: "c",
      includeAllLabels: false,
    });

    expect(scene.labels.map((label) => label.id).sort()).toEqual([
      "a",
      "b",
      "c",
    ]);
    expect(scene.nodeById.get("c")?.lineWidth).toBe(1.5);
    expect(scene.edges.find((edge) => edge.id === "ab")?.width).toBe(2);
    expect(scene.edges.find((edge) => edge.id === "bc")?.width).toBe(2);
    expect(scene.edges.find((edge) => edge.id === "ac")?.width).toBe(1.35);
    expect(scene.edges.find((edge) => edge.id === "ac")?.color[3]).toBeLessThan(
      64,
    );
  });

  it("accepts edge endpoints mutated by the force renderer", () => {
    const scene = buildGpuNetworkScene({
      nodes: [node({ id: "a", x: 1, y: 1 }), node({ id: "b", x: 2, y: 2 })],
      edges: [
        {
          id: "ab",
          source: { id: "a" },
          target: { id: "b" },
          relationship_type: "edge",
        } as unknown as GraphEdge,
      ],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
    });

    expect(scene.edgeStats.rendered).toBe(1);
    expect(scene.edges[0]).toMatchObject({
      id: "ab",
      source: "a",
      target: "b",
    });
  });

  it("scales GPU graph positions around the visible graph center", () => {
    const scene = buildGpuNetworkScene({
      nodes: [node({ id: "a", x: 0, y: 0 }), node({ id: "b", x: 10, y: 20 })],
      edges: [
        { id: "ab", source: "a", target: "b", relationship_type: "edge" },
      ],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: true,
      spacingScale: 2,
    });

    expect(scene.spacing).toEqual({ scale: 2, center: [5, 10] });
    expect(scene.nodeById.get("a")?.position).toEqual([-5, -10]);
    expect(scene.nodeById.get("b")?.position).toEqual([15, 30]);
    expect(scene.edges[0].sourcePosition).toEqual([-5, -10]);
    expect(scene.edges[0].targetPosition).toEqual([15, 30]);
    expect(scene.bounds).toEqual({ minX: -5, minY: -10, maxX: 15, maxY: 30 });
    expect(unscaleGpuGraphPosition([15, 30], scene.spacing)).toEqual([10, 20]);
  });

  it("clamps invalid spacing scales to the supported range", () => {
    expect(clampGpuGraphSpacingScale(0.5)).toBe(1);
    expect(clampGpuGraphSpacingScale(4)).toBe(3);
    expect(clampGpuGraphSpacingScale(Number.NaN)).toBe(1);
  });

  it("samples loaded edges at low zoom while keeping selected incident edges", () => {
    const nodes = Array.from({ length: 14 }, (_, index) =>
      node({ id: `n${index}`, x: index, y: index }),
    );
    const edges: GraphEdge[] = Array.from({ length: 12 }, (_, index) => ({
      id: `e${index}`,
      source: `n${index + 1}`,
      target: `n${index + 2}`,
      relationship_type: "edge",
      lod_rank: index + 20,
    }));
    edges[8] = {
      id: "important-edge",
      source: "n8",
      target: "n9",
      relationship_type: "edge",
      lod_rank: 1,
    };
    edges[1] = {
      id: "selected-edge",
      source: "n0",
      target: "n10",
      relationship_type: "edge",
      lod_rank: 500,
    };

    const scene = buildGpuNetworkScene({
      nodes,
      edges,
      highlightedPath: [],
      selectedNodeId: "n0",
      includeAllLabels: false,
      edgeLodLimit: 3,
    });

    expect(scene.edgeStats.total).toBe(12);
    expect(scene.edgeStats.rendered).toBe(4);
    expect(scene.edgeStats.hiddenByLod).toBe(8);
    expect(scene.edges.map((edge) => edge.id)).toEqual([
      "e0",
      "selected-edge",
      "e4",
      "important-edge",
    ]);
  });

  it("chooses edge LOD limits by zoom band", () => {
    expect(gpuEdgeLodLimitForZoom(5)).toBeLessThan(
      gpuEdgeLodLimitForZoom(6) ?? Number.POSITIVE_INFINITY,
    );
    expect(gpuEdgeLodLimitForZoom(6)).toBeLessThan(
      gpuEdgeLodLimitForZoom(8) ?? Number.POSITIVE_INFINITY,
    );
    expect(gpuEdgeLodLimitForZoom(9)).toBeNull();
  });

  it("dims spotlighted-out nodes and incident edges", () => {
    const scene = buildGpuNetworkScene({
      nodes: [
        node({ id: "a", entity_type: "keep", x: 1, y: 1 }),
        node({ id: "b", entity_type: "dim", x: 2, y: 2 }),
      ],
      edges: [
        { id: "ab", source: "a", target: "b", relationship_type: "edge" },
      ],
      highlightedPath: [],
      selectedNodeId: null,
      spotlightKeys: new Set(["keep"]),
      includeAllLabels: false,
    });

    expect(scene.nodeById.get("b")?.fillColor[3]).toBeLessThan(255);
    expect(scene.edges[0].color[3]).toBeLessThan(64);
  });

  it("parses hex colors and falls back on unsupported formats", () => {
    expect(parseCssColor("#abc", [1, 2, 3, 4])).toEqual([170, 187, 204, 255]);
    expect(parseCssColor("#01020380", [1, 2, 3, 4])).toEqual([1, 2, 3, 128]);
    expect(parseCssColor("rgba(1, 2, 3, 0.5)", [1, 2, 3, 4])).toEqual([
      1, 2, 3, 4,
    ]);
  });
});
