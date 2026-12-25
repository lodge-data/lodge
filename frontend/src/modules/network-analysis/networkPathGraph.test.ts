import { describe, expect, it } from "vitest";
import { parseHighlightPath } from "./graphCommandParsers";
import { buildPathGraph, highlightedPathEdgeKeys } from "./networkPathGraph";
import type { GraphEdge, GraphNode } from "./types";

const IDS = [
  "00000000-0000-4000-8000-000000000001",
  "00000000-0000-4000-8000-000000000002",
  "00000000-0000-4000-8000-000000000003",
];

function node(id: string, label = id): GraphNode {
  return {
    id,
    label,
    entity_type: "organization",
    mention_count: 1,
    source_document_count: 0,
    metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 0 },
  };
}

function edge(id: string, source: string, target: string): GraphEdge {
  return { id, source, target, relationship_type: "related_to" };
}

describe("network path graph", () => {
  it("isolates ordered path steps and excludes chords between path nodes", () => {
    const graph = buildPathGraph(
      IDS,
      IDS.map((id) => node(id)),
      [
        edge("first", IDS[0], IDS[1]),
        edge("second", IDS[1], IDS[2]),
        edge("chord", IDS[0], IDS[2]),
      ],
    );

    expect(graph?.nodes.map((item) => item.id)).toEqual(IDS);
    expect(graph?.edges.map((item) => item.id)).toEqual(["first", "second"]);
    expect(graph?.meta).toMatchObject({
      returned_nodes: 3,
      returned_edges: 2,
    });
  });

  it("refuses path-only data when any ordered step is missing", () => {
    expect(
      buildPathGraph(
        IDS,
        IDS.map((id) => node(id)),
        [edge("first-a", IDS[0], IDS[1]), edge("first-b", IDS[0], IDS[1])],
      ),
    ).toBeNull();
  });

  it("builds directional keys for every consecutive path step", () => {
    const keys = highlightedPathEdgeKeys(IDS);

    expect(keys).toHaveLength(4);
    expect(keys.has(`${IDS[0]}\u0000${IDS[1]}`)).toBe(true);
    expect(keys.has(`${IDS[1]}\u0000${IDS[0]}`)).toBe(true);
    expect(keys.has(`${IDS[0]}\u0000${IDS[2]}`)).toBe(false);
  });
});

describe("highlight-path command parsing", () => {
  it("normalizes SQL-shaped nodes and edges before they reach the canvas", () => {
    const parsed = parseHighlightPath({
      entity_ids: IDS.slice(0, 2),
      nodes: [
        {
          entity_id: IDS[0],
          canonical_name: "Incident",
          entity_type: "quality_incident",
        },
        {
          entity_id: IDS[1],
          canonical_name: "Inspection",
          entity_type: "inspection",
        },
      ],
      edges: [
        {
          id: "path-edge",
          from_entity_id: IDS[0],
          to_entity_id: IDS[1],
          edge_type: "documented_by_inspection",
        },
      ],
    });

    expect(parsed?.nodes).toMatchObject([
      { id: IDS[0], label: "Incident" },
      { id: IDS[1], label: "Inspection" },
    ]);
    expect(parsed?.edges).toEqual([
      {
        id: "path-edge",
        source: IDS[0],
        target: IDS[1],
        relationship_type: "documented_by_inspection",
        lod_rank: undefined,
      },
    ]);
  });

  it("rejects invalid or repeated path entity ids", () => {
    expect(
      parseHighlightPath({ entity_ids: [IDS[0], "not-an-entity-id"] }),
    ).toBeNull();
    expect(parseHighlightPath({ entity_ids: [IDS[0], IDS[0]] })).toBeNull();
  });
});
