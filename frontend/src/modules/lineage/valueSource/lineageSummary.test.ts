import { describe, expect, it } from "vitest";
import type { LineageResponse } from "../api";
import { lineageText, summarizeLineage } from "./lineageSummary";

const t = (message: string, values: Record<string, string | number> = {}) =>
  message
    .replace(/\{(\w+)\}/g, (match, key: string) => (key !== "count" && key in values ? String(values[key]) : match))
    .replace(/\{count, plural, one \{([^}]*)\} other \{([^}]*)\}\}/g, (_m, one: string, other: string) =>
      (values.count === 1 ? one : other).replace("#", String(values.count)),
    );

function node(kind: string, id: string, depth: number, name: string | null, accessible = true) {
  return { kind, id, depth, name, accessible, project_id: accessible ? "p" : null } as LineageResponse["nodes"][number];
}

function edge(upstream: string, downstream: string) {
  const [upstreamKind, upstreamId] = upstream.split(":");
  const [downstreamKind, downstreamId] = downstream.split(":");
  return {
    id: `${upstream}>${downstream}`,
    upstream_kind: upstreamKind,
    upstream_id: upstreamId,
    downstream_kind: downstreamKind,
    downstream_id: downstreamId,
    edge_type: "derived",
    edge_count: 1,
    has_locator_provenance: false,
    granular_edge_sample_id: null,
  } as LineageResponse["edges"][number];
}

const origin = node("entity", "invoice", 0, "INV-1");

describe("summarizeLineage", () => {
  it("names the one original and counts the longest path", () => {
    const chain: LineageResponse = {
      origin,
      nodes: [origin, node("datatable", "clean", 1, "Invoices (clean)"), node("datatable", "raw", 2, "Invoices.xlsx")],
      edges: [edge("datatable:raw", "datatable:clean"), edge("datatable:clean", "entity:invoice")],
    };
    const summary = summarizeLineage(chain);
    expect(summary).toEqual({ originals: ["Invoices.xlsx"], unnamedOriginals: 0, steps: 2, partial: false });
    expect(lineageText(summary, t)).toBe("From Invoices.xlsx · 2 steps");
  });

  it("counts an original the reader may not see without naming it", () => {
    const chain: LineageResponse = {
      origin,
      nodes: [origin, node("datatable", "raw", 1, "Invoices.xlsx"), node("datatable", "secret", 1, "Payroll", false)],
      edges: [edge("datatable:raw", "entity:invoice"), edge("datatable:secret", "entity:invoice")],
      limits: {
        depth: 8, max_nodes: 2, max_edges: null, max_ms: 1, elapsed_ms: 1,
        node_limit_reached: true, edge_limit_reached: false, time_limit_reached: false,
      },
    };
    const summary = summarizeLineage(chain);
    expect(summary.originals).toEqual(["Invoices.xlsx"]);
    expect(summary.unnamedOriginals).toBe(1);
    expect(lineageText(summary, t)).toBe("From 2 sources · 1 step or more");
    expect(lineageText(summary, t)).not.toContain("Payroll");
  });

  it("says when nothing upstream is recorded", () => {
    expect(lineageText(summarizeLineage({ origin, nodes: [origin], edges: [] }), t)).toBe("No upstream recorded");
  });
});
