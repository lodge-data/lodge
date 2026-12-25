import { describe, expect, it } from "vitest";
import {
  networkEntityDetailPath,
  ontologyEntityDetailPath,
} from "./entityDetailPaths";

describe("entity detail paths", () => {
  it("bounds ontology entity detail payloads", () => {
    expect(
      ontologyEntityDetailPath("entity/id", {
        relationshipLimit: 40,
        facetLimit: 80,
      }),
    ).toBe(
      "/ontology/entities/entity%2Fid?relationship_limit=40&facet_limit=80",
    );
  });

  it("bounds network entity detail payloads", () => {
    expect(
      networkEntityDetailPath("entity/id", "project/id", {
        relationshipLimit: 32,
      }),
    ).toBe(
      "/network/entity/entity%2Fid?project_id=project%2Fid&relationship_limit=32",
    );
  });

  it("names the sections a summary read leaves out", () => {
    expect(
      networkEntityDetailPath("e", "p", {
        relationshipLimit: 4,
        includeRelationships: false,
        includeMetrics: false,
      }),
    ).toBe(
      "/network/entity/e?project_id=p&relationship_limit=4&include_relationships=false&include_metrics=false",
    );
    expect(
      networkEntityDetailPath("e", "p", {
        relationshipLimit: 4,
        includeRelationships: true,
        includeMetrics: true,
      }),
    ).toBe("/network/entity/e?project_id=p&relationship_limit=4");
  });
});
