import { describe, expect, it } from "vitest";
import type { AssetKind } from "@/modules/workspace/api";
import type { LineageEdge, LineageNode, LineageResponse } from "./api";
import {
  buildLineageGraph,
  decorateLineageGraph,
  layoutLineageGraph,
  type LineageRFNode,
} from "./AssetLineageGraphModel";

function node(kind: AssetKind, id: string, name = id): LineageNode {
  return {
    kind,
    id,
    depth: 1,
    project_id: "project-1",
    accessible: true,
    avatar_url: null,
    name,
  };
}

function edge(
  id: string,
  [upstreamKind, upstreamId]: [AssetKind, string],
  [downstreamKind, downstreamId]: [AssetKind, string],
  edgeType: string,
  edgeCount = 1,
): LineageEdge {
  return {
    id,
    upstream_kind: upstreamKind,
    upstream_id: upstreamId,
    downstream_kind: downstreamKind,
    downstream_id: downstreamId,
    edge_type: edgeType,
    edge_count: edgeCount,
    has_locator_provenance: false,
    granular_edge_sample_id: null,
  };
}

const P: [AssetKind, string] = ["workflow_automation", "pipeline"];
const SYNC: [AssetKind, string] = ["connector", "box-scores"];
const RAW: [AssetKind, string] = ["datatable", "raw"];
const TOTALS_TRANSFORM: [AssetKind, string] = ["transform", "season-totals"];
const TOTALS: [AssetKind, string] = ["datatable", "totals"];
const REPORT: [AssetKind, string] = ["datatable", "report"];
const ROSTER_SYNC: [AssetKind, string] = ["connector", "roster"];
const ROSTER: [AssetKind, string] = ["datatable", "roster-table"];
const ATHLETE: [AssetKind, string] = ["entity", "athlete"];

/** Athlete lineage: a pipeline syncs box scores and totals them; a roster
 * connector syncs on its own schedule. */
function athleteLineage(extraEdges: LineageEdge[] = [], extraNodes: LineageNode[] = []) {
  const upstream: LineageResponse = {
    origin: { ...node(...ATHLETE), depth: 0 },
    nodes: [
      node(...P),
      node(...SYNC),
      node(...RAW),
      node(...TOTALS_TRANSFORM),
      node(...TOTALS),
      node(...REPORT),
      node(...ROSTER_SYNC),
      node(...ROSTER),
      ...extraNodes,
    ],
    edges: [
      edge("runs-sync", P, SYNC, "runs"),
      edge("runs-totals", P, TOTALS_TRANSFORM, "runs"),
      edge("sync-raw", SYNC, RAW, "produces"),
      edge("raw-totals", RAW, TOTALS_TRANSFORM, "consumed_by"),
      edge("totals-out", TOTALS_TRANSFORM, TOTALS, "produces"),
      edge("pipeline-report", P, REPORT, "produces"),
      edge("totals-athlete", TOTALS, ATHLETE, "produces", 4),
      edge("roster-sync", ROSTER_SYNC, ROSTER, "produces"),
      edge("roster-athlete", ROSTER, ATHLETE, "produces"),
      ...extraEdges,
    ],
  };
  const downstream: LineageResponse = { ...upstream, nodes: [], edges: [] };
  return { upstream, downstream };
}

function build(
  collapsed: string[] = [],
  lineage = athleteLineage(),
  assetKindFilters: AssetKind[] = [],
) {
  return buildLineageGraph({
    originKind: "entity",
    originId: "athlete",
    ...lineage,
    assetKindFilters,
    collapsedPipelineKeys: new Set(collapsed),
  });
}

function byId(nodes: LineageRFNode[]) {
  return new Map(nodes.map((item) => [item.id, item]));
}

describe("pipeline grouping in the lineage graph", () => {
  it("nests the steps a pipeline ran and keeps a stand-alone connector at top level", () => {
    const { nodes, edges } = build();
    const nodesById = byId(nodes);

    const group = nodesById.get("workflow_automation:pipeline");
    expect(group?.type).toBe("lineagePipelineGroup");
    expect(group?.data.pipeline).toMatchObject({ collapsed: false });
    expect(group?.data.pipeline?.memberKeys).toHaveLength(2);

    for (const member of ["connector:box-scores", "transform:season-totals"]) {
      expect(nodesById.get(member)).toMatchObject({
        parentId: "workflow_automation:pipeline",
        extent: "parent",
      });
    }
    for (const topLevel of [
      "datatable:raw",
      "connector:roster",
      "datatable:roster-table",
      "datatable:totals",
      "datatable:report",
      "entity:athlete",
    ]) {
      expect(nodesById.get(topLevel)?.parentId).toBeUndefined();
    }
    // React Flow requires a parent ahead of its children.
    const order = nodes.map((item) => item.id);
    expect(order.indexOf("workflow_automation:pipeline")).toBeLessThan(
      order.indexOf("transform:season-totals"),
    );
    // Children sit inside the group's box.
    const child = nodesById.get("transform:season-totals")!;
    expect(child.position.x).toBeGreaterThanOrEqual(0);
    expect(child.position.y).toBeGreaterThan(0);
    expect(child.position.x + child.width!).toBeLessThanOrEqual(group!.width!);
    expect(child.position.y + child.height!).toBeLessThanOrEqual(group!.height!);

    const edgeIds = edges.map((item) => item.id).sort();
    // Containment is the box, not a line.
    expect(edgeIds).not.toContain("runs-sync");
    expect(edgeIds).not.toContain("runs-totals");
    expect(edgeIds).toContain("pipeline-report");
    expect(edgeIds).toContain("totals-out");
  });

  it("collapses a pipeline to one node and aggregates edges onto it", () => {
    const lineage = athleteLineage([
      edge("sync-athlete", SYNC, ATHLETE, "produces", 3),
    ]);
    const { nodes, edges } = build(["workflow_automation:pipeline"], lineage);
    const nodesById = byId(nodes);

    const pipeline = nodesById.get("workflow_automation:pipeline");
    expect(pipeline?.type).toBe("lineage");
    expect(pipeline?.data.pipeline).toMatchObject({ collapsed: true });
    expect(pipeline?.data.pipeline?.memberKeys).toHaveLength(2);
    for (const hidden of ["connector:box-scores", "transform:season-totals"]) {
      expect(nodesById.has(hidden)).toBe(false);
    }
    expect(nodesById.get("connector:roster")).toBeDefined();

    const summary = edges.map((item) => [
      item.source,
      item.target,
      item.data!.edge.edge_type,
      item.data!.edge.edge_count,
    ]);
    expect(summary).toEqual(
      expect.arrayContaining([
        ["workflow_automation:pipeline", "datatable:totals", "produces", 1],
        ["workflow_automation:pipeline", "datatable:report", "produces", 1],
        ["workflow_automation:pipeline", "entity:athlete", "produces", 3],
        ["workflow_automation:pipeline", "datatable:raw", "produces", 1],
        ["datatable:raw", "workflow_automation:pipeline", "consumed_by", 1],
        ["connector:roster", "datatable:roster-table", "produces", 1],
      ]),
    );
    // Edges between two members and runs edges disappear.
    expect(
      edges.filter(
        (item) =>
          item.source === "workflow_automation:pipeline" &&
          item.target === "workflow_automation:pipeline",
      ),
    ).toEqual([]);
    expect(edges.some((item) => item.data!.edge.edge_type === "runs")).toBe(false);
  });

  it("merges parallel edges from several members into one edge with the summed count", () => {
    const lineage = athleteLineage([
      edge("sync-totals", SYNC, TOTALS, "produces", 2),
    ]);
    const { edges } = build(["workflow_automation:pipeline"], lineage);

    const merged = edges.filter(
      (item) =>
        item.source === "workflow_automation:pipeline" && item.target === "datatable:totals",
    );
    expect(merged).toHaveLength(1);
    expect(merged[0]!.data!.edge.edge_count).toBe(3);
    expect(merged[0]!.data!.edge.upstream_kind).toBe("workflow_automation");
  });

  it("rings a collapsed pipeline that holds the origin", () => {
    const lineage = athleteLineage();
    const transformOrigin = {
      upstream: { ...lineage.upstream, origin: { ...node(...TOTALS_TRANSFORM), depth: 0 } },
      downstream: lineage.downstream,
    };
    const { nodes } = buildLineageGraph({
      originKind: "transform",
      originId: "season-totals",
      ...transformOrigin,
      assetKindFilters: [],
      collapsedPipelineKeys: new Set(["workflow_automation:pipeline"]),
    });

    expect(byId(nodes).get("workflow_automation:pipeline")?.data.pipeline).toMatchObject({
      containsSelection: true,
    });
  });

  it("restyles focus on a laid-out graph without moving anything", () => {
    const laidOut = layoutLineageGraph({
      originKind: "entity",
      originId: "athlete",
      ...athleteLineage(),
      assetKindFilters: [],
      collapsedPipelineKeys: new Set(["workflow_automation:pipeline"]),
    });
    const focused = decorateLineageGraph(laidOut, {
      focusedNodeKey: "transform:season-totals",
      selectedEdgeId: "roster-sync",
    });

    const pipeline = byId(focused.nodes).get("workflow_automation:pipeline")!;
    expect(pipeline.data.pipeline?.containsSelection).toBe(true);
    expect(focused.nodes.map((item) => item.position)).toEqual(
      laidOut.nodes.map((item) => item.position),
    );
    expect(focused.edges.find((item) => item.id === "roster-sync")?.style?.strokeWidth).toBe(2.5);
  });

  it("puts a step run by two pipelines in the first and draws the other runs edge", () => {
    const other: [AssetKind, string] = ["workflow_automation", "zz-backfill"];
    const lineage = athleteLineage(
      [edge("other-runs-totals", other, TOTALS_TRANSFORM, "runs")],
      [node(...other)],
    );
    const { nodes, edges } = build([], lineage);

    expect(byId(nodes).get("transform:season-totals")?.parentId).toBe(
      "workflow_automation:pipeline",
    );
    expect(byId(nodes).get("workflow_automation:zz-backfill")?.type).toBe("lineage");
    expect(edges.map((item) => item.id)).toContain("other-runs-totals");
  });

  it("does not group when pipelines are filtered out", () => {
    const { nodes, edges } = build([], athleteLineage(), ["connector", "datatable", "transform"]);

    expect(nodes.some((item) => item.type === "lineagePipelineGroup")).toBe(false);
    expect(nodes.every((item) => item.parentId === undefined)).toBe(true);
    expect(edges.some((item) => item.data!.edge.edge_type === "runs")).toBe(false);
  });
});
