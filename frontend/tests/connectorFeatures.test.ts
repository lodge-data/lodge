import { describe, expect, it } from "vitest";
import {
  parseRequestSlicingFeature,
  requestSlicingAdvancedFields,
  requestSlicingSummaries,
  selectedRequestSlicingStreams,
} from "../src/modules/admin/connectors/connectorFeatures";

const featurePayload = {
  request_slicing: {
    enabled: true,
    stream_field: "streams",
    default_streams: ["teams"],
    partition_field: "partitions",
    auto_partition_field: "auto_partition",
    max_requests_field: "max_requests_per_stream",
    max_records_field: "max_records_per_stream",
    advanced_fields: [
      "partitions",
      "auto_partition",
      "max_requests_per_stream",
      "max_records_per_stream",
    ],
    partition_fields: [
      {
        config_key: "season",
        list_key: "seasons",
        title: "Seasons",
        discoverable: false,
      },
      {
        config_key: "team",
        list_key: "teams",
        title: "Teams",
        discoverable: true,
      },
      {
        config_key: "conference",
        list_key: "conferences",
        title: "Conferences",
        discoverable: true,
      },
    ],
    streams: [
      {
        key: "teams",
        title: "Teams",
        table_name: "sports_teams",
        params: [],
        required: [],
        required_any: [],
      },
      {
        key: "team_stats",
        title: "Team Stats",
        table_name: "sports_team_stats",
        params: [
          { config_key: "season", query_name: "season" },
          { config_key: "team", query_name: "team" },
        ],
        required: ["season"],
        required_any: [["team", "conference"]],
      },
      {
        key: "recruits",
        title: "Recruits",
        table_name: "sports_recruits",
        params: [
          { config_key: "season", query_name: "year" },
          { config_key: "team", query_name: "team" },
        ],
        required: [],
        required_any: [["season", "team"]],
        auto_discover: ["season"],
      },
    ],
  },
};

describe("connector request slicing feature helpers", () => {
  it("parses feature metadata and falls back to default streams", () => {
    const feature = parseRequestSlicingFeature(featurePayload);

    expect(feature).not.toBeNull();
    expect(selectedRequestSlicingStreams({}, feature!)).toEqual(["teams"]);
    expect(requestSlicingSummaries({}, feature!)[0]).toMatchObject({
      key: "teams",
      configuredRequestCount: 1,
    });
    expect(requestSlicingAdvancedFields(feature!)).toEqual(
      new Set([
        "partitions",
        "auto_partition",
        "max_requests_per_stream",
        "max_records_per_stream",
      ]),
    );
  });

  it("summarizes configured fanout and auto-discovered fields", () => {
    const feature = parseRequestSlicingFeature(featurePayload)!;

    const summaries = requestSlicingSummaries(
      {
        streams: ["team_stats"],
        partitions: { seasons: ["2025", "2026"] },
      },
      feature,
    );

    expect(summaries).toMatchObject([
      {
        key: "team_stats",
        configuredFields: ["season"],
        autoDiscoveredFields: ["team"],
        missingRequirements: [],
        configuredRequestCount: null,
      },
    ]);
  });

  it("surfaces missing required fields when auto discovery cannot cover them", () => {
    const feature = parseRequestSlicingFeature(featurePayload)!;

    const summaries = requestSlicingSummaries(
      {
        streams: ["team_stats"],
        auto_partition: false,
      },
      feature,
    );

    expect(summaries[0].missingRequirements).toEqual([
      "Seasons",
      "Teams or Conferences",
    ]);
  });

  it("summarizes stream-scoped auto-discovered fields", () => {
    const feature = parseRequestSlicingFeature(featurePayload)!;

    const summaries = requestSlicingSummaries(
      {
        streams: ["recruits"],
      },
      feature,
    );

    expect(summaries).toMatchObject([
      {
        key: "recruits",
        autoDiscoveredFields: ["season"],
        missingRequirements: [],
        configuredRequestCount: null,
      },
    ]);
  });
});
