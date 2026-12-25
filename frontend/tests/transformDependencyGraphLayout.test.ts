import { describe, expect, it } from "vitest";

import type {
  DependencyGraphEdge,
  DependencyGraphNode,
  DependencyGraphResponse,
} from "@/modules/transforms/api";
import {
  EDGE_LABEL_HEIGHT,
  EDGE_LABEL_WIDTH,
  NODE_WIDTH,
  layoutTransformDependencyGraph,
  smoothEdgePath,
  transformNodeHeight,
  type TransformGraphLayout,
} from "@/modules/transforms/transformDependencyGraphLayout";

interface Box {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

function node(
  id: string,
  displayName: string,
  kind: string,
  extra: Partial<DependencyGraphNode> = {},
): DependencyGraphNode {
  return {
    id,
    display_name: displayName,
    kind,
    output_asset_kind: "datatable",
    output_asset_id: `dt-${id}`,
    schedule_cron: null,
    archived_at: null,
    ...extra,
  };
}

function edge(from: string, to: string): DependencyGraphEdge {
  return {
    from_transform_id: from,
    to_transform_id: to,
    via_asset_kind: "datatable",
    via_asset_id: `dt-${from}`,
  };
}

function intersects(a: Box, b: Box): boolean {
  return (
    a.x < b.x + b.width &&
    b.x < a.x + a.width &&
    a.y < b.y + b.height &&
    b.y < a.y + a.height
  );
}

function nodeBoxes(result: TransformGraphLayout): Box[] {
  return result.nodes.map((n) => ({
    id: n.node.id,
    x: n.x,
    y: n.y,
    width: n.width,
    height: n.height,
  }));
}

function labelBoxes(result: TransformGraphLayout): Box[] {
  return result.edges.map((e) => ({
    id: e.id,
    x: e.labelX - EDGE_LABEL_WIDTH / 2,
    y: e.labelY - EDGE_LABEL_HEIGHT / 2,
    width: EDGE_LABEL_WIDTH,
    height: EDGE_LABEL_HEIGHT,
  }));
}

function expectNoOverlaps(result: TransformGraphLayout) {
  const nodes = nodeBoxes(result);
  const labels = labelBoxes(result);
  const collisions: string[] = [];
  const all = [...nodes, ...labels];
  for (let i = 0; i < all.length; i++) {
    for (let j = i + 1; j < all.length; j++) {
      if (intersects(all[i], all[j])) {
        collisions.push(`${all[i].id} x ${all[j].id}`);
      }
    }
  }
  expect(collisions).toEqual([]);
}

/** 10 Python sources feeding 2 SQL sinks through datatables, the shape
 * that previously drew the sink column on top of long source names. */
function vx30Graph(): DependencyGraphResponse {
  const names = [
    "VX30 model: life-cycle cost by fiscal year (BY2024 $M)",
    "VX30 model: first unit equipped (M1 and M2 brigades)",
    "VX30 model: procurement quantity ramp by lot",
    "VX30 model: sustainment cost per vehicle-year",
    "VX30 model: schedule risk by milestone",
    "VX30 model: industrial base capacity by vendor",
    "VX30 model: learning curve unit cost",
    "VX30 model: O&S cost drivers",
    "VX30 model: fielding plan by installation",
    "VX30 model: RDT&E obligation profile",
  ];
  const nodes = names.map((name, i) =>
    node(
      `py${i}`,
      name,
      "python",
      i === 3
        ? { schedule_cron: "0 6 * * 1" }
        : i === 7
          ? { output_asset_id: null }
          : {},
    ),
  );
  nodes.push(node("sqlA", "VX30 decision summary: cost vs schedule", "sql"));
  nodes.push(
    node("sqlB", "VX30 SBIR briefing rollup", "sql", { output_asset_id: null }),
  );
  const edges: DependencyGraphEdge[] = [];
  for (let i = 0; i < 10; i++) {
    if (i < 7) edges.push(edge(`py${i}`, "sqlA"));
    if (i >= 4) edges.push(edge(`py${i}`, "sqlB"));
  }
  return { nodes, edges };
}

/** ~60 transforms over six layers with skip-layer edges. */
function largeGraph(): DependencyGraphResponse {
  let seed = 7;
  const rnd = () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
  const layerSizes = [14, 14, 12, 10, 6, 4];
  const byLayer: string[][] = [];
  const nodes: DependencyGraphNode[] = [];
  const edges: DependencyGraphEdge[] = [];
  let k = 0;
  layerSizes.forEach((count, layerIndex) => {
    byLayer.push([]);
    for (let i = 0; i < count; i++) {
      const id = `n${k++}`;
      byLayer[layerIndex].push(id);
      nodes.push(
        node(
          id,
          `Layer ${layerIndex} transform ${i}: customer rollup join with reference data`,
          layerIndex % 2 ? "sql" : "python",
          i % 6 === 0 ? { output_asset_id: null } : {},
        ),
      );
    }
  });
  for (let layerIndex = 1; layerIndex < layerSizes.length; layerIndex++) {
    for (const id of byLayer[layerIndex]) {
      const fanIn = 1 + Math.floor(rnd() * 3);
      const seen = new Set<string>();
      for (let j = 0; j < fanIn; j++) {
        const sourceLayer = Math.max(0, layerIndex - 1 - (rnd() < 0.2 ? 1 : 0));
        const layer = byLayer[sourceLayer];
        const source = layer[Math.floor(rnd() * layer.length)];
        if (seen.has(source)) continue;
        seen.add(source);
        edges.push(edge(source, id));
      }
    }
  }
  return { nodes, edges };
}

describe("layoutTransformDependencyGraph", () => {
  it("lays out the 10-source, 2-sink graph with no overlapping nodes or labels", () => {
    const result = layoutTransformDependencyGraph(vx30Graph());
    expect(result.nodes).toHaveLength(12);
    expect(result.edges).toHaveLength(13);
    expectNoOverlaps(result);
  });

  it("places sources left of sinks with a label gap between the layers", () => {
    const result = layoutTransformDependencyGraph(vx30Graph());
    const sources = result.nodes.filter((n) => n.node.kind === "python");
    const sinks = result.nodes.filter((n) => n.node.kind === "sql");
    const sourcesRight = Math.max(...sources.map((n) => n.x + n.width));
    const sinksLeft = Math.min(...sinks.map((n) => n.x));
    expect(sinksLeft - sourcesRight).toBeGreaterThanOrEqual(EDGE_LABEL_WIDTH);
    for (const e of result.edges) {
      expect(e.labelX).toBeGreaterThan(sourcesRight);
      expect(e.labelX).toBeLessThan(sinksLeft);
    }
  });

  it("sizes every node from the renderer's row metrics", () => {
    const graph = vx30Graph();
    const result = layoutTransformDependencyGraph(graph);
    for (const placed of result.nodes) {
      expect(placed.width).toBe(NODE_WIDTH);
      expect(placed.height).toBe(transformNodeHeight(placed.node));
    }
    const plain = transformNodeHeight(node("a", "a", "sql"));
    const withCron = transformNodeHeight(
      node("b", "b", "sql", { schedule_cron: "0 6 * * 1" }),
    );
    const withCronUnmaterialized = transformNodeHeight(
      node("c", "c", "sql", { schedule_cron: "0 6 * * 1", output_asset_id: null }),
    );
    expect(withCron).toBeGreaterThan(plain);
    expect(withCronUnmaterialized).toBeGreaterThan(withCron);
  });

  it("stays overlap-free for a single node", () => {
    const result = layoutTransformDependencyGraph({
      nodes: [node("only", "Only transform", "sql")],
      edges: [],
    });
    expect(result.nodes).toHaveLength(1);
    expect(result.edges).toHaveLength(0);
    expectNoOverlaps(result);
  });

  it("stays overlap-free for ~60 transforms across six layers", () => {
    const graph = largeGraph();
    const result = layoutTransformDependencyGraph(graph);
    expect(result.nodes).toHaveLength(60);
    expect(result.edges).toHaveLength(graph.edges.length);
    expectNoOverlaps(result);
  });

  it("tolerates cycles and self-loops without overlaps", () => {
    const result = layoutTransformDependencyGraph({
      nodes: [
        node("a", "A", "sql"),
        node("b", "B", "sql"),
        node("c", "C", "python"),
      ],
      edges: [edge("a", "b"), edge("b", "c"), edge("c", "a"), edge("b", "b")],
    });
    expect(result.nodes).toHaveLength(3);
    expect(result.edges).toHaveLength(4);
    expectNoOverlaps(result);
    for (const e of result.edges) {
      expect(Number.isFinite(e.labelX) && Number.isFinite(e.labelY)).toBe(true);
    }
  });

  it("drops edges whose endpoints are missing and de-duplicates repeats", () => {
    const result = layoutTransformDependencyGraph({
      nodes: [node("a", "A", "sql"), node("b", "B", "sql")],
      edges: [edge("a", "b"), edge("a", "b"), edge("a", "ghost")],
    });
    expect(result.edges.map((e) => [e.source, e.target])).toEqual([["a", "b"]]);
  });

  it("is deterministic regardless of backend row order", () => {
    const graph = vx30Graph();
    const reversed = {
      nodes: [...graph.nodes].reverse(),
      edges: [...graph.edges].reverse(),
    };
    const byId = (r: TransformGraphLayout) =>
      Object.fromEntries(r.nodes.map((n) => [n.node.id, [n.x, n.y]]));
    expect(byId(layoutTransformDependencyGraph(reversed))).toEqual(
      byId(layoutTransformDependencyGraph(graph)),
    );
  });
});

describe("smoothEdgePath", () => {
  it("passes through every waypoint", () => {
    const d = smoothEdgePath([
      { x: 0, y: 0 },
      { x: 50, y: 20 },
      { x: 100, y: 0 },
    ]);
    expect(d).toBe("M 0,0 C 25,0 25,20 50,20 C 75,20 75,0 100,0");
  });

  it("returns an empty path for no points", () => {
    expect(smoothEdgePath([])).toBe("");
  });
});
