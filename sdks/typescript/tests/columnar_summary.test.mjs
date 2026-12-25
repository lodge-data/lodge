import assert from "node:assert/strict";
import test from "node:test";

import { createOntologyReads } from "../dist/ontology.js";

const PROJECT = "00000000-0000-4000-8000-000000000001";
const ENTITY = "00000000-0000-4000-8000-0000000000aa";

function reads(response, capture) {
  return createOntologyReads(
    {
      get: async () => ({ items: [] }),
      post: async (_path, _query, body) => {
        capture.body = body;
        return response;
      },
    },
    PROJECT,
  );
}

function cohort(sdk, valueFields) {
  return sdk.queryEntitiesTimeSeriesSummary({
    entityType: "person",
    propertyNames: ["season", "team", "pts", "name"],
    fields: [],
    historySummary: {
      start: "2025-08-01T00:00:00Z",
      end: "2026-07-31T23:59:59Z",
      anchorProperty: "season",
      groupBy: ["team"],
      wireFormat: "compact",
      valueFields,
      windows: [
        {
          key: "2025-26",
          start: "2025-08-01T00:00:00Z",
          end: "2026-07-31T23:59:59Z",
        },
      ],
    },
  });
}

const envelope = {
  as_of: "2026-07-31T23:59:59Z",
  summaries_complete: true,
  has_more: false,
  next_cursor: null,
  requested_limit: 1000,
  effective_limit: 1000,
};

test("public compact format is sent as columnar and decoded to ordinary summaries", async () => {
  const capture = {};
  const sdk = reads(
    {
      ...envelope,
      summary_format: {
        version: 3,
        group_by: ["team"],
        groups: [["A"], ["B"]],
        property_names: ["season", "team", "pts", "name"],
        value_fields: ["numeric_count", "sum", "first", "last"],
        timestamps: ["2025-11-01T00:00:00+00:00"],
        windows: ["2025-26"],
      },
      items: [
        {
          entity_id: ENTITY,
          entity: { id: ENTITY, canonical_name: "Ada" },
          values: [],
          summaries: [
            [0, 1, 1, [0], ["2025-26", "B", 11, [0, null, "x", "y"]]],
            [0, 0, 3, [0], [null, null, [3, 36, 11, 13], null]],
          ],
        },
      ],
    },
    capture,
  );

  const result = await cohort(sdk, ["numeric_count", "sum", "first", "last"]);

  assert.equal(capture.body.history_summary.wire_format, "columnar");
  assert.equal(result.items[0].entityId, ENTITY);
  assert.equal(result.items[0].entity.canonical_name, "Ada");
  assert.deepEqual(result.items[0].summaries, [
    {
      window: "2025-26",
      group: { team: "B" },
      observation_count: 1,
      timestamps: ["2025-11-01T00:00:00+00:00"],
      values: {
        season: { numeric_count: 0, sum: null, first: "2025-26", last: "2025-26" },
        team: { numeric_count: 0, sum: null, first: "B", last: "B" },
        pts: { numeric_count: 1, sum: 11, first: 11, last: 11 },
        name: { numeric_count: 0, sum: null, first: "x", last: "y" },
      },
    },
    {
      window: "2025-26",
      group: { team: "A" },
      observation_count: 3,
      timestamps: ["2025-11-01T00:00:00+00:00"],
      values: { pts: { numeric_count: 3, sum: 36, first: 11, last: 13 } },
    },
  ]);
});

test("a bare number expands to every requested field", async () => {
  const sdk = reads(
    {
      ...envelope,
      summary_format: {
        version: 3,
        group_by: [],
        groups: [[]],
        property_names: ["pts"],
        value_fields: ["count", "numeric_count", "sum", "mean", "min", "max", "first", "last", "source_ref_ids"],
        timestamps: [],
        windows: [],
      },
      items: [
        { entity_id: ENTITY, entity: {}, values: [], summaries: [[null, 0, 1, [], [2.5]]] },
      ],
    },
    {},
  );

  const result = await cohort(sdk, undefined);

  assert.deepEqual(result.items[0].summaries, [
    {
      group: {},
      observation_count: 1,
      timestamps: [],
      values: {
        pts: {
          count: 1,
          numeric_count: 1,
          sum: 2.5,
          mean: 2.5,
          min: 2.5,
          max: 2.5,
          first: 2.5,
          last: 2.5,
          source_ref_ids: [],
        },
      },
    },
  ]);
});

test("version 2 responses from earlier servers still decode", async () => {
  const sdk = reads(
    {
      ...envelope,
      summary_format: {
        version: 2,
        group_by: ["team"],
        property_names: ["pts"],
        value_fields: ["numeric_count", "sum"],
        timestamps: [],
        windows: ["2025-26"],
      },
      items: [
        { entity_id: ENTITY, entity: {}, values: [], summaries: [[0, ["A"], 1, [], [[1, 4]]]] },
      ],
    },
    {},
  );

  const result = await cohort(sdk, ["numeric_count", "sum"]);

  assert.deepEqual(result.items[0].summaries[0].values, {
    pts: { numeric_count: 1, sum: 4 },
  });
});

test("malformed columnar summaries are rejected", async () => {
  const format = {
    version: 3,
    group_by: ["team"],
    groups: [["A"]],
    property_names: ["pts"],
    value_fields: ["numeric_count", "sum"],
    timestamps: [],
    windows: [],
  };
  for (const summary of [
    [null, 5, 1, [], [1]],
    [null, 0, 1, [], [1, 2]],
    [null, 0, 1, [4], [1]],
    [null, 0, 1, [], [[1]]],
    [0, 0, 1, [], [1]],
    [null, 0, 1, [], [Number.NaN]],
  ]) {
    const sdk = reads(
      {
        ...envelope,
        summary_format: format,
        items: [{ entity_id: ENTITY, entity: {}, values: [], summaries: [summary] }],
      },
      {},
    );
    await assert.rejects(() => cohort(sdk, ["numeric_count", "sum"]), /ompact|finite/);
  }
});
