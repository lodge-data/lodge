import { describe, expect, it, vi } from "vitest";
import { createOntologyReads } from "../../../../sdks/typescript/src/ontology";

describe("complete batched histories", () => {
  it("preserves overlapping and expired records through the workspace SDK", async () => {
    const histories = {
      role: [
        { value: "Athlete", valid_from: "2018-01-01", valid_to: "2022-01-01" },
        { value: "Coach", valid_from: "2020-01-01", valid_to: null },
      ],
    };
    const post = vi.fn().mockResolvedValue({
      histories_complete: true,
      items: [
        {
          entity_id: "11111111-1111-4111-8111-111111111111",
          values: [],
          histories,
        },
      ],
    });
    const sdk = createOntologyReads({ get: vi.fn(), post }, "project");
    const result = await sdk.getEntitiesTimeSeriesSnapshot(
      ["11111111-1111-4111-8111-111111111111"],
      {
        asOf: "2026-09-09T00:00:00Z",
        propertyNames: ["role"],
        includeHistory: true,
      },
    );
    expect(post).toHaveBeenCalledWith(
      "/ontology/entities/timeseries-snapshot/batch",
      { project_id: "project" },
      expect.objectContaining({
        include_history: true,
        property_names: ["role"],
      }),
      { read: true },
    );
    expect(result.historiesComplete).toBe(true);
    expect(result.items[0].histories).toEqual(histories);
  });
  it("does not label an older or incomplete response complete", async () => {
    const sdk = createOntologyReads(
      { get: vi.fn(), post: vi.fn().mockResolvedValue({ items: [] }) },
      "project",
    );
    expect(
      (
        await sdk.getEntitiesTimeSeriesSnapshot(
          ["11111111-1111-4111-8111-111111111111"],
          {
            asOf: "2026-09-09T00:00:00Z",
            propertyNames: ["role"],
            includeHistory: true,
          },
        )
      ).historiesComplete,
    ).toBe(false);
  });
  it("sends grouped summary options and preserves completeness and evidence", async () => {
    const summaries = [
      {
        group: { organization: "A" },
        observation_count: 2,
        timestamps: ["2025-01-01T00:00:00Z", "2025-02-01T00:00:00Z"],
        values: {
          points: {
            count: 2,
            numeric_count: 2,
            sum: 30,
            mean: 15,
            min: 10,
            max: 20,
            first: 10,
            last: 20,
            source_ref_ids: ["source-1"],
          },
        },
      },
    ];
    const post = vi.fn().mockResolvedValue({
      summaries_complete: true,
      items: [{ entity_id: "11111111-1111-4111-8111-111111111111", summaries }],
    });
    const sdk = createOntologyReads({ get: vi.fn(), post }, "project");
    const result = await sdk.getEntitiesTimeSeriesSnapshot(
      ["11111111-1111-4111-8111-111111111111"],
      {
        asOf: "2025-03-01T00:00:00Z",
        includeSnapshot: false,
        propertyNames: ["points", "organization"],
        historySummary: {
          start: "2025-01-01T00:00:00Z",
          end: "2025-03-01T00:00:00Z",
          anchorProperty: "points",
          groupBy: ["organization"],
          timestampMode: "bounds",
          includeSourceRefs: false,
        },
      },
    );
    expect(post).toHaveBeenCalledWith(
      "/ontology/entities/timeseries-snapshot/batch",
      { project_id: "project" },
      expect.objectContaining({
        include_snapshot: false,
        history_summary: {
          start: "2025-01-01T00:00:00Z",
          end: "2025-03-01T00:00:00Z",
          anchor_property: "points",
          group_by: ["organization"],
          timestamp_mode: "bounds",
          include_source_refs: false,
        },
      }),
      { ownRetry: true },
    );
    expect(result.summariesComplete).toBe(true);
    expect(result.items[0].summaries).toEqual(summaries);
    expect(result.items[0].histories).toBeUndefined();
  });

  it("queries a complete filtered summary cohort in one ontology request", async () => {
    const post = vi.fn().mockResolvedValue({
      summaries_complete: true,
      summary_format: {
        version: 2,
        group_by: ["teammarket"],
        property_names: ["gp", "teammarket"],
        value_fields: ["numeric_count", "sum", "min", "max", "last"],
        timestamps: ["2025-11-01T00:00:00Z"],
        windows: ["2025-26"],
      },
      has_more: false,
      next_cursor: null,
      requested_limit: 10_000,
      effective_limit: 8_333,
      items: [
        {
          entity_id: "11111111-1111-4111-8111-111111111111",
          entity: {
            id: "11111111-1111-4111-8111-111111111111",
            properties: { gender: "MALE" },
          },
          summaries: [
            [
              0,
              ["Wisconsin"],
              1,
              [0],
              [
                [1, 1, 1, 1, 1],
                [0, null, null, null, "Wisconsin"],
              ],
            ],
          ],
        },
      ],
    });
    const sdk = createOntologyReads({ get: vi.fn(), post }, "project");

    const result = await sdk.queryEntitiesTimeSeriesSummary({
      entityType: "person",
      prop: ["gender:eq:MALE"],
      groupFilters: { teammarket: ["Wisconsin"] },
      fields: ["fullname", "gender"],
      view: "summary",
      propertyNames: ["gp", "teammarket"],
      limit: 10_000,
      historySummary: {
        start: "2025-08-01T00:00:00Z",
        end: "2026-07-31T23:59:59Z",
        anchorProperty: "gp",
        groupBy: ["teammarket"],
        timestampMode: "all",
        includeSourceRefs: false,
        wireFormat: "compact",
        valueFields: ["numeric_count", "sum", "min", "max", "last"],
        windows: [
          {
            key: "2025-26",
            start: "2025-08-01T00:00:00Z",
            end: "2026-07-31T23:59:59Z",
          },
        ],
      },
    });

    expect(post).toHaveBeenCalledWith(
      "/ontology/entities/timeseries-snapshot/batch",
      { project_id: "project" },
      expect.objectContaining({
        entity_ids: [],
        cohort: expect.objectContaining({
          entity_type: "person",
          prop: ["gender:eq:MALE"],
          group_filters: { teammarket: ["Wisconsin"] },
          view: "summary",
          limit: 10_000,
        }),
        include_snapshot: false,
        history_summary: expect.objectContaining({
          wire_format: "columnar",
          value_fields: ["numeric_count", "sum", "min", "max", "last"],
          windows: [
            {
              key: "2025-26",
              start: "2025-08-01T00:00:00Z",
              end: "2026-07-31T23:59:59Z",
            },
          ],
        }),
      }),
      { ownRetry: true },
    );
    expect(result.summariesComplete).toBe(true);
    expect(result.hasMore).toBe(false);
    expect(result.requestedLimit).toBe(10_000);
    expect(result.effectiveLimit).toBe(8_333);
    expect(result.items[0].entity?.properties).toEqual({ gender: "MALE" });
    expect(result.items[0].summaries).toEqual([
      {
        window: "2025-26",
        group: { teammarket: "Wisconsin" },
        observation_count: 1,
        timestamps: ["2025-11-01T00:00:00Z"],
        values: {
          gp: {
            numeric_count: 1,
            sum: 1,
            min: 1,
            max: 1,
            last: 1,
          },
          teammarket: {
            numeric_count: 0,
            sum: null,
            min: null,
            max: null,
            last: "Wisconsin",
          },
        },
      },
    ]);
  });
});
