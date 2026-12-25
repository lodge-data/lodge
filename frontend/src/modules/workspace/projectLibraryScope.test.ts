import { describe, expect, it } from "vitest";
import type { WorkspaceFilters } from "./FilterBar";
import { withLibraryScope } from "./projectLibraryScope";

const filters: WorkspaceFilters = {
  kinds: ["entity"],
  freshness: "recent",
  qualityStatuses: ["pass"],
  ownerId: "owner-1",
  tags: ["reviewed"],
  includeArchived: true,
  liveOnly: false,
  allStrata: true,
  entityTypes: ["Person"],
  propertyFilters: { country: { kind: "multi", values: ["US"] } },
};

describe("withLibraryScope", () => {
  it("changes the browsed type without clearing independent filters", () => {
    expect(withLibraryScope(filters, ["document"])).toEqual({
      ...filters,
      kinds: ["document"],
      entityTypes: [],
      propertyFilters: {},
    });
  });

  it("keeps entity property filters while browsing entity subfolders", () => {
    expect(withLibraryScope(filters, ["entity"], ["Organization"])).toEqual({
      ...filters,
      kinds: ["entity"],
      entityTypes: ["Organization"],
    });
  });
});
