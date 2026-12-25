import { describe, expect, it } from "vitest";
import type { LineageEdge, LineageNode, LineageResponse } from "../api";
import { valueLineageGraph } from "./valueLineageGraph";
import type { TableLineage } from "./valueSourceApi";
import type { ValueSource } from "./valueSourceModel";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const ENTITY = "22222222-2222-4222-8222-222222222222";

function node(kind: string, id: string, name: string | null, depth = 1): LineageNode {
  return {
    kind: kind as LineageNode["kind"],
    id,
    depth,
    name,
    project_id: PROJECT,
    accessible: true,
    avatar_url: null,
  };
}

function link(upstream: [string, string], downstream: [string, string]): LineageEdge {
  return {
    id: `${upstream[1]}->${downstream[1]}`,
    upstream_kind: upstream[0] as LineageEdge["upstream_kind"],
    upstream_id: upstream[1],
    downstream_kind: downstream[0] as LineageEdge["downstream_kind"],
    downstream_id: downstream[1],
    edge_type: "produces",
    edge_count: 1,
    has_locator_provenance: false,
    granular_edge_sample_id: null,
  };
}

function source(kind: string, id: string, name: string | null = null): ValueSource {
  return {
    key: `${kind}:${id}`,
    kind,
    id,
    name,
    identity: null,
    columns: [],
    href: null,
    rowKey: null,
    mappingId: null,
    writtenAt: null,
    citation: null,
    transactionId: null,
    fingerprint: null,
    superseded: false,
  };
}

function table(overrides: Partial<TableLineage> = {}): TableLineage {
  return { name: "Roster", updatedAt: null, mapping: null, connector: null, methods: [], partial: false, ...overrides };
}

const entity: [string, string] = ["entity", ENTITY];

/** Record <- roster <- tab <- sheet, and record <- other <- other sheet. */
function recordChain(): LineageResponse {
  return {
    origin: node("entity", ENTITY, "Gessa Whitlow", 0),
    nodes: [
      node("entity", ENTITY, "Gessa Whitlow", 0),
      node("datatable", "t-roster", "Roster"),
      node("datatable", "t-tab", "Roster tab", 2),
      node("connector", "c-sheet", "Roster sheet", 3),
      node("datatable", "t-other", "Other"),
      node("connector", "c-other", "Other sheet", 2),
    ],
    edges: [
      link(["datatable", "t-roster"], entity),
      link(["datatable", "t-tab"], ["datatable", "t-roster"]),
      link(["connector", "c-sheet"], ["datatable", "t-tab"]),
      link(["datatable", "t-other"], entity),
      link(["connector", "c-other"], ["datatable", "t-other"]),
    ],
  };
}

const keys = (graph: LineageResponse) => graph.nodes.map((item) => `${item.kind}:${item.id}`).sort();
const edgeKeys = (graph: LineageResponse) =>
  graph.edges.map((edge) => `${edge.upstream_id}->${edge.downstream_id}:${edge.edge_type}`).sort();

describe("valueLineageGraph", () => {
  it("keeps only the value's sources and what feeds them", () => {
    const graph = valueLineageGraph({
      chain: recordChain(),
      sourceChains: [],
      sources: [source("datatable", "t-roster")],
      tables: new Map(),
      projectId: PROJECT,
    });

    expect(graph.origin.id).toBe(ENTITY);
    expect(keys(graph)).toEqual(["connector:c-sheet", "datatable:t-roster", "datatable:t-tab"]);
    expect(edgeKeys(graph)).toEqual([
      "c-sheet->t-tab:produces",
      "t-roster->22222222-2222-4222-8222-222222222222:produces",
      "t-tab->t-roster:produces",
    ]);
  });

  it("routes a mapped table through the mapping that wrote the value, under its connector", () => {
    const graph = valueLineageGraph({
      chain: recordChain(),
      sourceChains: [],
      sources: [source("datatable", "t-roster")],
      tables: new Map([
        [
          "t-roster",
          table({
            mapping: { id: "m-1", name: "Athlete record", version: 2 },
            connector: { id: "c-direct", name: "Roster connector", lastSyncAt: null },
          }),
        ],
      ]),
      projectId: PROJECT,
    });

    expect(keys(graph)).toContain("tabular_ontology_mapping:m-1");
    expect(keys(graph)).toContain("connector:c-direct");
    expect(edgeKeys(graph)).toEqual(
      expect.arrayContaining([
        "t-roster->m-1:mapped",
        `m-1->${ENTITY}:wrote`,
        "c-direct->t-roster:synced",
      ]),
    );
    // The direct table-to-record edge gives way to the mapping.
    expect(edgeKeys(graph)).not.toContain(`t-roster->${ENTITY}:produces`);
  });

  it("joins the chain of a source the record's chain does not reach", () => {
    const own: LineageResponse = {
      origin: node("document", "d-1", "Contract.pdf"),
      nodes: [node("document", "d-1", "Contract.pdf"), node("connector", "c-drive", "Drive", 2)],
      edges: [link(["connector", "c-drive"], ["document", "d-1"])],
    };
    const graph = valueLineageGraph({
      chain: recordChain(),
      sourceChains: [own],
      sources: [source("document", "d-1", "Contract.pdf")],
      tables: new Map(),
      projectId: PROJECT,
    });

    expect(keys(graph)).toEqual(["connector:c-drive", "document:d-1"]);
    expect(edgeKeys(graph)).toEqual(
      ["c-drive->d-1:produces", `d-1->${ENTITY}:source`].sort(),
    );
  });

  it("names a source the reads left unnamed and adds one no read returned", () => {
    const chain = recordChain();
    chain.nodes = chain.nodes.map((item) => (item.id === "t-roster" ? { ...item, name: null } : item));
    const graph = valueLineageGraph({
      chain,
      sourceChains: [],
      sources: [source("datatable", "t-roster", "Roster"), source("datatable", "t-new", "New sheet")],
      tables: new Map(),
      projectId: PROJECT,
    });

    expect(graph.nodes.find((item) => item.id === "t-roster")?.name).toBe("Roster");
    expect(graph.nodes.find((item) => item.id === "t-new")).toMatchObject({ name: "New sheet", project_id: PROJECT });
    expect(edgeKeys(graph)).toContain(`t-new->${ENTITY}:source`);
  });

  it("shows nothing upstream when the value has no sources", () => {
    const graph = valueLineageGraph({
      chain: recordChain(),
      sourceChains: [],
      sources: [],
      tables: new Map(),
      projectId: PROJECT,
    });

    expect(graph.nodes).toEqual([]);
    expect(graph.edges).toEqual([]);
  });
});
