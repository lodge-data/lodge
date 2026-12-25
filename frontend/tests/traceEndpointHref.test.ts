import { describe, expect, it } from "vitest";

import { traceEndpointHref } from "../src/modules/lineage/traceLinks";
import type { TraceNode } from "../src/modules/lineage/api";

const projectId = "11111111-1111-4111-8111-111111111111";
const assetId = "22222222-2222-4222-8222-222222222222";

function traceNode(overrides: Partial<TraceNode> = {}): TraceNode {
  return {
    kind: "document",
    id: assetId,
    depth: 1,
    project_id: projectId,
    accessible: true,
    state: "available",
    staleness: "fresh",
    latest_materialization_id: null,
    latest_materialized_at: null,
    latest_run_id: null,
    ...overrides,
  };
}

describe("traceEndpointHref", () => {
  it("builds locator-aware links using the endpoint node's project id", () => {
    expect(
      traceEndpointHref({
        kind: "document",
        id: assetId,
        node: traceNode(),
        locator: { paragraph_id: 8 },
      }),
    ).toBe(`/projects/${projectId}/documents/${assetId}/open#paragraph=8`);
  });

  it("uses locationPath when a kind has a direct content surface", () => {
    expect(
      traceEndpointHref({
        kind: "datatable",
        id: assetId,
        node: traceNode({ kind: "datatable" }),
        locator: { row_ids: [42] },
      }),
    ).toBe(`/projects/${projectId}/tables/${assetId}/open#rows=42`);
  });

  it("does not build links for restricted, deleted, or projectless endpoints", () => {
    expect(
      traceEndpointHref({
        kind: "document",
        id: assetId,
        node: traceNode({ accessible: false, state: "restricted" }),
        locator: { paragraph_id: 8 },
      }),
    ).toBeNull();
    expect(
      traceEndpointHref({
        kind: "document",
        id: assetId,
        node: traceNode({ state: "deleted" }),
        locator: { paragraph_id: 8 },
      }),
    ).toBeNull();
    expect(
      traceEndpointHref({
        kind: "document",
        id: assetId,
        node: traceNode({ project_id: null }),
        locator: { paragraph_id: 8 },
      }),
    ).toBeNull();
  });
});
