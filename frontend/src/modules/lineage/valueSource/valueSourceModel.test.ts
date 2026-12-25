import { describe, expect, it } from "vitest";
import type { PropertyProvenanceRecord } from "@/modules/network-analysis/types";
import type { AssetTraceResponse } from "../api";
import {
  contributingRecordIds,
  groupSourcesByAsset,
  groupSourcesByValue,
  identityText,
  sourcesFromProvenance,
  sourcesFromTrace,
  valueAgreement,
} from "./valueSourceModel";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const ENTITY = "22222222-2222-4222-8222-222222222222";
const MERGED = "33333333-3333-4333-8333-333333333333";
const ROSTER = "44444444-4444-4444-8444-444444444444";
const RECRUITING = "55555555-5555-4555-8555-555555555555";

function record(
  overrides: Partial<PropertyProvenanceRecord> & {
    tableId: string;
    rowKey: string;
  },
): PropertyProvenanceRecord {
  const { tableId, rowKey, ...rest } = overrides;
  return {
    id: `${tableId}:${rowKey}`,
    target_kind: "entity_property",
    property_name: "height_in",
    value_fingerprint: "fp-70",
    value_type: "number",
    status: "active",
    source: {
      kind: "datatable",
      id: tableId,
      locator: { row_key: rowKey },
      breadcrumb: `Table > row ${rowKey}`,
    },
    output: {
      kind: "entity",
      entity_id: ENTITY,
      relationship_id: null,
      locator: { property: "height_in" },
      breadcrumb: "Entity > height_in",
    },
    mapping_id: "mapping-1",
    materialization_run_id: "run-1",
    source_transaction_id: null,
    document_id: null,
    document_chunk_id: null,
    source_columns: ["height_in"],
    identity_values: { email: "maya@example.com", _tabular: "hidden" },
    emitter: {},
    confidence: null,
    created_at: "2026-10-21T19:14:07",
    ...rest,
  };
}

const trace = {
  origin: {
    kind: "entity",
    id: ENTITY,
    depth: 0,
    project_id: PROJECT,
    accessible: true,
    name: "Maya Okafor",
    state: "available",
    staleness: "unknown",
    latest_materialization_id: null,
    latest_materialized_at: null,
    latest_run_id: null,
  },
  nodes: [
    {
      kind: "entity",
      id: ENTITY,
      depth: 0,
      project_id: PROJECT,
      accessible: true,
      name: "Maya Okafor",
    },
    {
      kind: "datatable",
      id: ROSTER,
      depth: 1,
      project_id: PROJECT,
      accessible: true,
      name: "Roster Sheet",
      latest_materialized_at: "2026-10-21T19:09:00",
    },
    {
      kind: "connector",
      id: "c-1",
      depth: 2,
      project_id: null,
      accessible: false,
      name: null,
    },
  ].map((node) => ({
    state: "available",
    staleness: "unknown",
    latest_materialization_id: null,
    latest_materialized_at: null,
    latest_run_id: null,
    ...node,
  })) as AssetTraceResponse["nodes"],
  edges: [
    {
      id: "edge-1",
      upstream_kind: "datatable",
      upstream_id: ROSTER,
      downstream_kind: "entity",
      downstream_id: ENTITY,
      edge_type: "produces",
      locator: {
        row_key: "r1",
        identity: { email: "maya@example.com" },
        columns: ["height_in"],
      },
      target_locator: null,
      emitter_kind: "tabular",
      model_id: null,
      conversation_id: null,
      created_by: null,
      created_at: "2026-10-21T19:10:00",
      ai_provenance: null,
      evidence: {} as AssetTraceResponse["edges"][number]["evidence"],
      status_codes: [],
      policy_taint: [],
      policy_redacted: false,
    },
  ],
  statuses: [],
  limits: {
    depth: 1,
    max_nodes: 3,
    max_ms: 0,
    elapsed_ms: 0,
    depth_limit_reached: false,
    node_limit_reached: false,
    time_limit_reached: false,
  },
  direction: "upstream",
  locator: null,
} as unknown as AssetTraceResponse;

describe("value source model", () => {
  it("lists each provenance source once, linked to its row with #locator", () => {
    const sources = sourcesFromProvenance(
      [
        record({ tableId: ROSTER, rowKey: "r1" }),
        record({ tableId: ROSTER, rowKey: "r1", id: "duplicate" }),
        record({
          tableId: RECRUITING,
          rowKey: "r9",
          value_fingerprint: "fp-71",
          output: {
            kind: "entity",
            entity_id: MERGED,
            relationship_id: null,
            locator: null,
            breadcrumb: null,
          },
        }),
      ],
      PROJECT,
      trace,
    );
    expect(sources.map((source) => [source.name, source.rowKey])).toEqual([
      ["Roster Sheet", "r1"],
      [null, "r9"],
    ]);
    expect(sources[0]?.href).toBe(
      `/projects/${PROJECT}/tables/${ROSTER}/open#locator=${encodeURIComponent(JSON.stringify({ row_key: "r1", columns: ["height_in"] }))}`,
    );
    expect(sources[0]?.identity).toBe("email: maya@example.com");
    expect(sources[0]?.mappingId).toBe("mapping-1");
  });

  it("has no link without a project to place it in", () => {
    expect(
      sourcesFromProvenance(
        [record({ tableId: ROSTER, rowKey: "r1" })],
        null,
        trace,
      )[0]?.href,
    ).toBeNull();
  });

  it("reads an entity's own sources from the trace's first hop", () => {
    const [source] = sourcesFromTrace(trace, PROJECT);
    expect(source).toMatchObject({
      kind: "datatable",
      id: ROSTER,
      name: "Roster Sheet",
      rowKey: "r1",
      identity: "email: maya@example.com",
      columns: ["height_in"],
    });
  });

  it("counts agreeing sources and names the records merged into the value", () => {
    const records = [
      record({ tableId: ROSTER, rowKey: "r1" }),
      record({
        tableId: RECRUITING,
        rowKey: "r9",
        value_fingerprint: "fp-71",
        output: {
          kind: "entity",
          entity_id: MERGED,
          relationship_id: null,
          locator: null,
          breadcrumb: null,
        },
      }),
      record({ tableId: RECRUITING, rowKey: "r8" }),
    ];
    expect(valueAgreement(records)).toEqual([
      { fingerprint: "fp-70", count: 2 },
      { fingerprint: "fp-71", count: 1 },
    ]);
    expect(contributingRecordIds(records)).toEqual([ENTITY, MERGED]);
  });

  it("does not count a superseded value as a disagreeing source", () => {
    const records = [
      record({ tableId: ROSTER, rowKey: "r1" }),
      record({ tableId: ROSTER, rowKey: "r1", value_fingerprint: "fp-69", status: "stale" }),
    ];
    expect(valueAgreement(records)).toEqual([{ fingerprint: "fp-70", count: 1 }]);
  });

  it("writes identity values as plain text, skipping internal ones", () => {
    expect(
      identityText({ email: "a@b.co", jersey: 4, nested: { a: 1 }, _row: "x" }),
    ).toBe("email: a@b.co, jersey: 4");
    expect(identityText(null)).toBeNull();
  });
});

it.each([
  { column: "height_in" },
  { cell: { row_key: "r1", column: "height_in" } },
])("keeps a single recorded source column", (locator) => {
  const result = sourcesFromTrace(
    { ...trace, edges: [{ ...trace.edges[0], locator }] },
    PROJECT,
  );
  expect(result[0].columns).toEqual(["height_in"]);
  expect(decodeURIComponent(result[0].href!)).toContain(
    '"columns":["height_in"]',
  );
});

describe("source grouping", () => {
  const base = {
    identity: null, columns: [], href: null, rowKey: null, mappingId: null,
    writtenAt: null, citation: null, transactionId: null,
  };
  const row = (id: string, key: string, fingerprint: string | null, superseded = false) => ({
    ...base, key, kind: "datatable", id, name: id, fingerprint, superseded,
  });

  it("groups rows under their table in first-seen order", () => {
    const groups = groupSourcesByAsset([row("roster", "a", "x"), row("recruiting", "b", "x"), row("roster", "c", "y")]);
    expect(groups.map((group) => [group.name, group.sources.map((source) => source.key)])).toEqual([
      ["roster", ["a", "c"]],
      ["recruiting", ["b"]],
    ]);
  });

  it("groups current sources by the value they agree on, replaced ones apart", () => {
    const { agreeing, superseded } = groupSourcesByValue([
      row("roster", "a", "70"),
      row("recruiting", "b", "71"),
      row("camp", "c", "71"),
      row("roster", "d", "69", true),
      row("notes", "e", null),
    ]);
    expect(agreeing.map((group) => group.sources.map((source) => source.key))).toEqual([["b", "c"], ["a"], ["e"]]);
    expect(superseded.map((source) => source.key)).toEqual(["d"]);
  });
});
