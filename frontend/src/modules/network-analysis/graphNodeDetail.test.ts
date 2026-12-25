import { describe, expect, it } from "vitest";
import {
  buildGraphNodeEntityDetail,
  hydrateGraphNodeEntityDetail,
} from "./graphNodeDetail";
import type { EntityDetail } from "./types";

function detail(overrides: Partial<EntityDetail> = {}): EntityDetail {
  return {
    id: "entity-1",
    entity_type: "person",
    canonical_name: "Ada Lovelace",
    aliases: [],
    properties: {},
    mention_count: 1,
    source_documents: ["current-source"],
    context_summary: "",
    metrics: {},
    relationships: [],
    ...overrides,
  };
}

describe("hydrateGraphNodeEntityDetail", () => {
  it("keeps the visible graph snapshot counters while hydrating profile fields", () => {
    const preview = detail({
      detail_status: "preview",
      canonical_name: "Preview name",
      mention_count: 42,
      source_documents: ["0", "1", "2"],
      metrics: {
        degree: 9,
        pagerank: 0.125,
        betweenness: 0.25,
        community: 4,
      },
    });
    const hydrated = detail({
      canonical_name: "Hydrated name",
      context_summary: "Full profile",
      mention_count: 1,
      metrics: {
        degree: 0,
        pagerank: 0,
        in_degree: 3,
      },
    });

    expect(hydrateGraphNodeEntityDetail(hydrated, preview)).toMatchObject({
      detail_status: "hydrated",
      canonical_name: "Hydrated name",
      context_summary: "Full profile",
      mention_count: 42,
      source_documents: ["0", "1", "2"],
      metrics: {
        degree: 9,
        pagerank: 0.125,
        betweenness: 0.25,
        community: 4,
        in_degree: 3,
      },
    });
  });

  it("uses hydrated values when no graph preview exists", () => {
    const hydrated = detail({
      mention_count: 7,
      source_documents: ["source-a", "source-b"],
      metrics: { degree: 2, pagerank: 0.5 },
    });

    expect(hydrateGraphNodeEntityDetail(hydrated, null)).toEqual({
      ...hydrated,
      detail_status: "hydrated",
    });
  });
});

describe("buildGraphNodeEntityDetail", () => {
  it("builds the fallback preview from the currently loaded graph", () => {
    const preview = buildGraphNodeEntityDetail(
      "entity-1",
      [
        {
          id: "entity-1",
          label: "Ada Lovelace",
          entity_type: "person",
          mention_count: 8,
          source_document_count: 2,
          metrics: {
            degree: 1,
            pagerank: 0.4,
            betweenness: 0.1,
            community: 2,
          },
        },
        {
          id: "entity-2",
          label: "Charles Babbage",
          entity_type: "person",
          mention_count: 3,
          source_document_count: 1,
          metrics: {
            degree: 1,
            pagerank: 0.2,
            betweenness: 0.05,
            community: 2,
          },
        },
      ],
      [
        {
          id: "relationship-1",
          source: "entity-1",
          target: "entity-2",
          relationship_type: "collaborated_with",
        },
      ],
    );

    expect(preview).toMatchObject({
      id: "entity-1",
      mention_count: 8,
      source_documents: ["0", "1"],
      metrics: { degree: 1, pagerank: 0.4 },
      relationships: [
        {
          id: "relationship-1",
          direction: "outgoing",
          entity_id: "entity-2",
        },
      ],
    });
  });
});
