import assert from "node:assert/strict";
import test from "node:test";

import { createOntologyReads } from "../dist/ontology.js";

test("summary projection uses the existing cohort read and exposes its compact index", async () => {
  let request;
  const reads = createOntologyReads(
    {
      get: async () => ({ items: [] }),
      post: async (_path, _query, body) => {
        request = body;
        return {
          as_of: "2022-01-01T00:00:00Z",
          items: [],
          summaries_complete: true,
          summary_index: {
            measures: { entity_count: 2 },
            windows: [],
            available_windows: [],
          },
        };
      },
    },
    "00000000-0000-4000-8000-000000000001",
  );

  const result = await reads.queryEntitiesTimeSeriesSummary({
    entityType: "person",
    propertyNames: ["gp"],
    fields: [],
    historySummary: {
      start: "2020-01-01T00:00:00Z",
      end: "2022-01-01T00:00:00Z",
      anchorProperty: "gp",
      projection: { measures: ["entity_count"] },
    },
  });

  assert.equal(request.history_summary.projection.measures[0], "entity_count");
  assert.deepEqual(result.summaryIndex.measures, { entity_count: 2 });
  assert.deepEqual(result.items, []);
});

test("summary transitions send the wire request and decode the response", async () => {
  let request;
  const reads = createOntologyReads(
    {
      get: async () => ({ items: [] }),
      post: async (_path, _query, body) => {
        request = body;
        return {
          as_of: "2022-01-01T00:00:00Z",
          items: [],
          summaries_complete: true,
          summary_index: { measures: {}, windows: [], available_windows: [] },
          summary_projection: { status: "current", fresh: true, revision: "r1" },
          summary_transitions: {
            dimension: "team",
            windows: ["s1", "s2"],
            values: ["share"],
            pairs: [{ from: "s1", to: "s2", moved: 1, stayed: 0, unsequenced: 0, departed: 0, arrived: 0 }],
            within: [{ window: "s1", moved: 0 }, { window: "s2", moved: 0 }],
            count_by: ["share"],
            count_columns: ["present", "moved", "stayed", "departed", "unsequenced"],
            counts: [[0, ["high"], 1, 1, 0, 0, 0]],
            membership_counts: [[0, ["high"], 1, 1]],
            row_columns: ["entity_id", "name", "from_window", "to_window", "outcome", "from_group", "to_group", "from_values", "to_values", "prior_values"],
            rows: [["e1", "Ann", 0, 1, "moved", "A", "B", [0.2], [0.3], null]],
            row_count: 1,
            has_more: false,
            next_cursor: null,
          },
        };
      },
    },
    "00000000-0000-4000-8000-000000000001",
  );

  const result = await reads.queryEntitiesTimeSeriesSummary({
    entityType: "person",
    propertyNames: ["team", "share", "first", "last"],
    historySummary: {
      start: "2020-01-01T00:00:00Z",
      end: "2022-01-01T00:00:00Z",
      anchorProperty: "team",
      groupBy: ["team"],
      windows: [
        { key: "s1", start: "2020-01-01T00:00:00Z", end: "2020-12-31T00:00:00Z" },
        { key: "s2", start: "2021-01-01T00:00:00Z", end: "2021-12-31T00:00:00Z" },
      ],
      projection: {
        transitions: {
          dimension: "team",
          sequence: { start: "first", end: "last" },
          values: ["share"],
          orderBy: "end",
          countBy: [{ field: "share", bins: [{ key: "high", gte: 0.1 }] }],
          rows: "moves",
          limit: 500,
        },
      },
    },
  });

  assert.deepEqual(request.history_summary.projection, {
    measures: [],
    transitions: {
      dimension: "team",
      sequence: { start: "first", end: "last" },
      values: ["share"],
      order_by: "end",
      count_by: [{ field: "share", bins: [{ key: "high", gte: 0.1 }] }],
      rows: "moves",
      limit: 500,
    },
  });
  assert.equal(result.summaryTransitions.pairs[0].moved, 1);
  assert.deepEqual(result.summaryTransitions.rows[0].slice(0, 5), ["e1", "Ann", 0, 1, "moved"]);
  assert.equal(result.summaryTransitions.hasMore, false);
  assert.deepEqual(result.summaryTransitions.countBy, ["share"]);
  assert.equal(result.summaryProjection.revision, "r1");
});

test("summary transitions refuse malformed options before any request", async () => {
  const reads = createOntologyReads(
    { get: async () => ({}), post: async () => assert.fail("no request") },
    "00000000-0000-4000-8000-000000000001",
  );
  const base = {
    entityType: "person",
    propertyNames: ["team"],
    historySummary: { start: "2020-01-01T00:00:00Z", end: "2022-01-01T00:00:00Z", anchorProperty: "team" },
  };
  for (const [transitions, message] of [
    [{ values: ["x"] }, /dimension/],
    [{ dimension: "team", rows: "some" }, /rows/],
    [{ dimension: "team", limit: 0 }, /limit/],
    [{ dimension: "team", countBy: [{ field: "x", bins: [{ key: "k", lt: "1" }] }] }, /finite number/],
    [{ dimension: "team", orderby: "end" }, /Unknown/],
  ]) {
    await assert.rejects(
      reads.queryEntitiesTimeSeriesSummary({
        ...base,
        historySummary: { ...base.historySummary, projection: { transitions } },
      }),
      message,
    );
  }
});
