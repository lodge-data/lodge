import { describe, expect, it } from "vitest";
import {
  filterPayload,
  matchesFilter,
} from "../src/modules/network-analysis/useMappingNetworkData";
import type {
  MappingConfig,
  MappingGraphResponse,
} from "../src/modules/network-analysis/types";

const mapping: MappingConfig = {
  id: "m1",
  display_name: "test",
  node_id_col: "id",
  node_label_col: null,
  edge_source_col: "s",
  edge_target_col: "t",
  edge_weight_col: null,
  color_by_col: null,
  size_by_col: null,
  shape_by_col: null,
  filters: [
    { col: "dept", type: "multi" },
    { col: "salary", type: "range" },
    { col: "hire_date", type: "daterange" },
  ],
};

const payload: {
  mapping: MappingConfig;
  nodes: MappingGraphResponse["nodes"];
  edges: MappingGraphResponse["edges"];
} = {
  mapping,
  nodes: [
    { id: "a", dept: "eng", salary: 100, hire_date: "2022-03-10" },
    { id: "b", dept: "bio", salary: 200, hire_date: "2023-06-15" },
    { id: "c", dept: "eng", salary: 300, hire_date: "2024-01-20" },
  ],
  edges: [
    { source: "a", target: "b" },
    { source: "b", target: "c" },
    { source: "a", target: "c" },
  ],
};

describe("matchesFilter", () => {
  it("multi matches any selected value", () => {
    expect(matchesFilter("eng", ["eng", "bio"], "multi")).toBe(true);
    expect(matchesFilter("ops", ["eng", "bio"], "multi")).toBe(false);
  });

  it("empty multi filter is a no-op", () => {
    expect(matchesFilter("anything", [], "multi")).toBe(true);
  });

  it("range respects numeric min/max", () => {
    expect(matchesFilter(150, { min: 100, max: 200 }, "range")).toBe(true);
    expect(matchesFilter(50, { min: 100, max: 200 }, "range")).toBe(false);
    expect(matchesFilter(250, { min: 100, max: 200 }, "range")).toBe(false);
  });

  it("daterange compares lexicographically on ISO strings", () => {
    expect(
      matchesFilter(
        "2023-06-15",
        { min: "2023-01-01", max: "2024-01-01" },
        "daterange",
      ),
    ).toBe(true);
    expect(
      matchesFilter(
        "2022-06-15",
        { min: "2023-01-01", max: "2024-01-01" },
        "daterange",
      ),
    ).toBe(false);
  });

  it("null/undefined values fail range/daterange", () => {
    expect(matchesFilter(null, { min: 0, max: 100 }, "range")).toBe(false);
    expect(
      matchesFilter(undefined, { min: "2023-01-01", max: null }, "daterange"),
    ).toBe(false);
  });
});

describe("filterPayload", () => {
  it("is a no-op when all filters are empty", () => {
    const result = filterPayload(payload, {});
    expect(result.nodes).toHaveLength(3);
    expect(result.edges).toHaveLength(3);
  });

  it("applies a multi filter and drops orphan edges", () => {
    const result = filterPayload(payload, { dept: ["eng"] });
    expect(result.nodes.map((n) => n.id)).toEqual(["a", "c"]);
    // The a-b and b-c edges lose their endpoints; only a-c survives.
    expect(result.edges).toHaveLength(1);
    expect(result.edges[0]).toMatchObject({ source: "a", target: "c" });
  });

  it("applies a range filter", () => {
    const result = filterPayload(payload, {
      salary: { min: 150, max: null },
    });
    expect(result.nodes.map((n) => n.id)).toEqual(["b", "c"]);
  });

  it("combines multi + range with AND semantics", () => {
    const result = filterPayload(payload, {
      dept: ["eng"],
      salary: { min: 200, max: null },
    });
    expect(result.nodes.map((n) => n.id)).toEqual(["c"]);
  });

  it("ignores filters for columns not in the mapping catalog", () => {
    const result = filterPayload(payload, {
      nonexistent_col: ["whatever"],
    });
    expect(result.nodes).toHaveLength(3);
  });

  it("does not throw when payload has no mapping block", () => {
    // Regression: entity-graph publications ship without a ``mapping``
    // block. Calling filterPayload with such a payload used to crash
    // on ``mapping.filters.map`` — surface "Cannot read properties of
    // undefined (reading 'filters')". The pane router is supposed to
    // dispatch those payloads to the entity viewer, but the hook must
    // also refuse to crash if a miswired source ever lands here.
    const noMapping = {
      mapping: undefined,
      nodes: payload.nodes,
      edges: payload.edges,
    };
    const result = filterPayload(noMapping, { dept: ["eng"] });
    // Without a catalog every filter is dropped, so all nodes survive.
    expect(result.nodes).toHaveLength(3);
    expect(result.edges).toHaveLength(3);
  });
});
