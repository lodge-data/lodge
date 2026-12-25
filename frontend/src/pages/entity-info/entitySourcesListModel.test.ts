import { describe, expect, it } from "vitest";
import type { EntitySourceListing } from "@/modules/network-analysis/types";
import { visibleEntitySources } from "./entitySourcesListModel";

function sources(count: number): EntitySourceListing[] {
  return Array.from({ length: count }, (_, index) => ({
    document_id: `document_${index + 1}`,
    title: `Document ${index + 1}`,
  }));
}

describe("entity source list rendering", () => {
  it("bounds the initial source preview", () => {
    const allSources = sources(150);

    const visibleSources = visibleEntitySources(allSources, false);

    expect(visibleSources).toHaveLength(60);
    expect(visibleSources.at(0)?.document_id).toBe("document_1");
    expect(visibleSources.at(-1)?.document_id).toBe("document_60");
  });

  it("returns every source after expansion", () => {
    const allSources = sources(150);

    expect(visibleEntitySources(allSources, true)).toHaveLength(150);
  });
});
