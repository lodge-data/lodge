import { describe, expect, it } from "vitest";
import type { LineageResponse } from "./api";
import {
  buildLineageGraph,
  FLOW_ANIMATION_EDGE_LIMIT,
  lineageKindOptions,
  NODE_WIDTH,
  wrappedLineCount,
} from "./AssetLineageGraphModel";

const emptyLineage: LineageResponse = {
  origin: {
    kind: "entity",
    id: "entity-1",
    depth: 0,
    project_id: "project-1",
    accessible: true,
    avatar_url: null,
    name: "Current Entity",
  },
  nodes: [],
  edges: [],
};

describe("AssetLineageGraphModel", () => {
  it("renders the origin node when no lineage edges are recorded", () => {
    const graph = buildLineageGraph({
      originKind: "entity",
      originId: "entity-1",
      upstream: emptyLineage,
      downstream: emptyLineage,
      assetKindFilters: [],
    });

    expect(graph.edges).toEqual([]);
    expect(graph.nodes).toHaveLength(1);
    expect(graph.nodes[0]?.id).toBe("entity:entity-1");
    expect(graph.nodes[0]?.data).toMatchObject({
      kind: "entity",
      id: "entity-1",
      name: "Current Entity",
      projectId: "project-1",
      isOrigin: true,
      accessible: true,
    });
  });

  it("includes the origin kind in filter options for one-node graphs", () => {
    expect(
      lineageKindOptions("entity", "entity-1", emptyLineage, emptyLineage),
    ).toMatchObject([{ value: "entity", count: 1 }]);
  });

  it("counts the lines a wrapped title needs", () => {
    expect(wrappedLineCount("Short name", 26)).toBe(1);
    expect(wrappedLineCount("The Army's XM-30 Mechanized Infantry Vehicle", 26)).toBe(3);
    // One unbroken token longer than a line is split across lines.
    expect(wrappedLineCount("a".repeat(60), 26)).toBe(3);
    expect(wrappedLineCount("", 26)).toBe(1);
  });

  it("makes long-named nodes taller and keeps the rank gap wider than the widest edge label", () => {
    const longName = "Evidence review: CRS-IF12094-2026-09-08 (Army XM-30 program overview)";
    const lineage: LineageResponse = {
      origin: { ...emptyLineage.origin, name: "Current Entity" },
      nodes: [
        {
          kind: "entity",
          id: "entity-2",
          depth: 1,
          project_id: "project-1",
          accessible: true,
          avatar_url: null,
          name: longName,
        },
      ],
      edges: [
        {
          id: "edge-1",
          upstream_kind: "entity",
          upstream_id: "entity-1",
          downstream_kind: "entity",
          downstream_id: "entity-2",
          edge_type: "consumed_by",
          edge_count: 5,
          has_locator_provenance: false,
        } as LineageResponse["edges"][number],
      ],
    };
    const graph = buildLineageGraph({
      originKind: "entity",
      originId: "entity-1",
      upstream: lineage,
      downstream: emptyLineage,
      assetKindFilters: [],
    });
    const origin = graph.nodes.find((n) => n.id === "entity:entity-1");
    const long = graph.nodes.find((n) => n.id === "entity:entity-2");
    expect(long?.height).toBeGreaterThan(origin?.height ?? Infinity);
    // "consumed by (5)" needs about 100px; the layers must be further apart than that.
    const gap = (long?.position.x ?? 0) - ((origin?.position.x ?? 0) + NODE_WIDTH);
    expect(gap).toBeGreaterThanOrEqual(100);
  });

  it("folds a source's synced copies into one node that expands to each copy", () => {
    const node = (kind: "datatable" | "file" | "connector", id: string, name: string, depth: number) => ({
      kind,
      id,
      depth,
      project_id: "project-1",
      accessible: true,
      avatar_url: null,
      name,
    });
    const link = (up: [string, string], down: [string, string], id: string) => ({
      id,
      upstream_kind: up[0] as "file",
      upstream_id: up[1],
      downstream_kind: down[0] as "datatable",
      downstream_id: down[1],
      edge_type: "produces",
      edge_count: 1,
      has_locator_provenance: false,
      granular_edge_sample_id: id,
    });
    const copies = ["f-1", "f-2", "f-3"];
    const upstream: LineageResponse = {
      origin: emptyLineage.origin,
      nodes: [
        emptyLineage.origin,
        node("datatable", "t-1", "Roster tab", 1),
        ...copies.map((id) => node("file", id, "Roster.xlsx", 2)),
        node("connector", "c-1", "Roster sheet", 3),
      ],
      edges: [
        link(["datatable", "t-1"], ["entity", "entity-1"], "e-table"),
        ...copies.map((id) => link(["file", id], ["datatable", "t-1"], `e-${id}`)),
        ...copies.map((id) => link(["connector", "c-1"], ["file", id], `e-sync-${id}`)),
      ],
    };
    const build = (expandedCopyKeys: Set<string>) =>
      buildLineageGraph({
        originKind: "entity",
        originId: "entity-1",
        upstream,
        downstream: emptyLineage,
        assetKindFilters: [],
        expandedCopyKeys,
      });

    const folded = build(new Set());
    expect(folded.nodes.map((n) => n.id).sort()).toEqual([
      "connector:c-1",
      "datatable:t-1",
      "entity:entity-1",
      "file:f-1",
    ]);
    expect(folded.nodes.find((n) => n.id === "file:f-1")?.data.copies).toMatchObject({
      memberKeys: ["file:f-1", "file:f-2", "file:f-3"],
      collapsed: true,
    });
    const intoTable = folded.edges.find((e) => e.source === "file:f-1" && e.target === "datatable:t-1");
    expect(intoTable?.data?.edge.edge_count).toBe(3);
    expect(folded.edges.filter((e) => e.source === "connector:c-1")).toHaveLength(1);

    const expanded = build(new Set(["file:f-1"]));
    expect(expanded.nodes.filter((n) => n.data.kind === "file")).toHaveLength(3);
    expect(expanded.edges).toHaveLength(7);
  });

  it("folds every input off the followed trail into one node per asset, opened a step at a time", () => {
    const node = (kind: "datatable" | "connector", id: string, depth: number) => ({
      kind,
      id,
      depth,
      project_id: "project-1",
      accessible: true,
      avatar_url: null,
      name: id,
    });
    const link = (up: [string, string], down: [string, string]) => ({
      id: `${up[1]}->${down[1]}`,
      upstream_kind: up[0] as "datatable",
      upstream_id: up[1],
      downstream_kind: down[0] as "datatable",
      downstream_id: down[1],
      edge_type: "derived_from",
      edge_count: 1,
      has_locator_provenance: false,
      granular_edge_sample_id: null,
    });
    const others = Array.from({ length: 40 }, (_, index) => `tab-${String(index).padStart(2, "0")}`);
    const upstream: LineageResponse = {
      origin: emptyLineage.origin,
      nodes: [
        node("datatable", "master", 1),
        node("datatable", "roster", 2),
        node("connector", "drive", 3),
        ...others.map((id) => node("datatable", id, 2)),
        node("connector", "other-drive", 3),
      ],
      edges: [
        link(["datatable", "master"], ["entity", "entity-1"]),
        link(["datatable", "roster"], ["datatable", "master"]),
        link(["connector", "drive"], ["datatable", "roster"]),
        ...others.map((id) => link(["datatable", id], ["datatable", "master"])),
        ...others.map((id) => link(["connector", "other-drive"], ["datatable", id])),
      ],
    };
    const build = (openedOtherKeys: Set<string>) =>
      buildLineageGraph({
        originKind: "entity",
        originId: "entity-1",
        upstream,
        downstream: emptyLineage,
        assetKindFilters: [],
        followedKeys: new Set(["datatable:master", "datatable:roster", "connector:drive"]),
        openedOtherKeys,
      });

    const folded = build(new Set());
    expect(folded.nodes.map((n) => n.id).sort()).toEqual([
      "connector:drive",
      "datatable:master",
      "datatable:roster",
      "datatable:tab-00",
      "entity:entity-1",
    ]);
    expect(folded.nodes.find((n) => n.id === "datatable:tab-00")?.data.others).toMatchObject({
      memberKeys: others.map((id) => `datatable:${id}`),
      upstreamCount: 1,
      collapsed: true,
    });
    expect(folded.edges.filter((e) => e.source === "datatable:tab-00")).toHaveLength(1);

    // Opening the fold shows each input; what feeds them folds one step up.
    const opened = build(new Set(["datatable:tab-00"]));
    expect(opened.nodes).toHaveLength(5 + others.length);
    expect(opened.nodes.find((n) => n.id === "connector:other-drive")?.data.others).toMatchObject({
      collapsed: true,
    });
  });

  it("marks the nodes nothing feeds as original sources only when asked", () => {
    const upstream = chainOf(["datatable:t-1", "entity:entity-1"], ["connector:c-1", "datatable:t-1"]);
    const marked = buildLineageGraph({
      originKind: "entity",
      originId: "entity-1",
      upstream,
      downstream: emptyLineage,
      assetKindFilters: [],
      markOriginalSources: true,
    });
    const original = (graph: typeof marked) =>
      graph.nodes.filter((n) => n.data.isOriginalSource).map((n) => n.id);

    expect(original(marked)).toEqual(["connector:c-1"]);
    expect(
      original(
        buildLineageGraph({
          originKind: "entity",
          originId: "entity-1",
          upstream,
          downstream: emptyLineage,
          assetKindFilters: [],
        }),
      ),
    ).toEqual([]);
  });

  it("animates the flow along edges until the graph is too large to repaint smoothly", () => {
    const build = (count: number) =>
      buildLineageGraph({
        originKind: "entity",
        originId: "entity-1",
        upstream: chainOf(
          ...Array.from({ length: count }, (_, index): [string, string] => [
            `datatable:t-${index}`,
            "entity:entity-1",
          ]),
        ),
        downstream: emptyLineage,
        assetKindFilters: [],
      });

    const small = build(2);
    expect(small.edges.every((edge) => edge.data?.flowing)).toBe(true);
    expect(small.edges[0]?.markerEnd).toBeTruthy();
    const large = build(FLOW_ANIMATION_EDGE_LIMIT + 1);
    expect(large.edges.some((edge) => edge.data?.flowing)).toBe(false);
  });
});

/** An upstream lineage from `[upstream, downstream]` pairs of "kind:id" keys. */
function chainOf(...links: [string, string][]): LineageResponse {
  const nodes = new Map<string, LineageResponse["nodes"][number]>();
  const edges = links.map(([up, down]) => {
    const [upKind, upId] = up.split(":") as [string, string];
    const [downKind, downId] = down.split(":") as [string, string];
    for (const [kind, id] of [
      [upKind, upId],
      [downKind, downId],
    ] as const) {
      nodes.set(`${kind}:${id}`, {
        kind: kind as LineageResponse["origin"]["kind"],
        id,
        depth: 1,
        project_id: "project-1",
        accessible: true,
        avatar_url: null,
        name: id,
      });
    }
    return {
      id: `${up}->${down}`,
      upstream_kind: upKind,
      upstream_id: upId,
      downstream_kind: downKind,
      downstream_id: downId,
      edge_type: "produces",
      edge_count: 1,
      has_locator_provenance: false,
      granular_edge_sample_id: null,
    } as LineageResponse["edges"][number];
  });
  return { origin: emptyLineage.origin, nodes: [...nodes.values()], edges };
}
