import { describe, expect, it } from "vitest";
import {
  entityFacetDetailPath,
  entityFacetSchemaPath,
} from "./useWorkspaceEntityFacets";

describe("workspace entity facet requests", () => {
  it("loads only schema for the initial filter menu", () => {
    expect(entityFacetSchemaPath("project-1")).toBe(
      "/ontology/entities/facets?project_id=project-1&include_property_stats=false",
    );
  });

  it("loads observed values for only the selected property", () => {
    expect(entityFacetDetailPath("project-1", "team name")).toBe(
      "/ontology/entities/facets?project_id=project-1&property_key=team+name&include_entity_types=false",
    );
  });

  it("matches all-strata record browsing without unused property metadata", () => {
    const path = entityFacetSchemaPath("project-1", {
      includeAll: true,
      includeProperties: false,
    });
    const params = new URLSearchParams(path.split("?")[1]);
    expect(params.get("include_all")).toBe("true");
    expect(params.get("include_properties")).toBe("false");
  });
});
