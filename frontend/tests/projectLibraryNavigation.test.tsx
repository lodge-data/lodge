import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { WorkspaceFacet } from "@/modules/workspace/api";
import type { WorkspaceFilters } from "@/modules/workspace/FilterBar";

const mocks = vi.hoisted(() => ({
  libraryState: { status: "loading" } as
    | { status: "loading" }
    | { status: "ready"; facets: WorkspaceFacet[] },
}));

vi.mock("@/modules/workspace/useProjectLibraryFacets", () => ({
  useProjectLibraryFacets: () => mocks.libraryState,
}));

vi.mock("@/modules/workspace/useWorkspaceEntityFacets", () => ({
  useWorkspaceEntityFacets: () => ({ state: { status: "idle" } }),
}));

import { ProjectLibraryNavigation } from "@/modules/workspace/ProjectLibraryNavigation";

const filters: WorkspaceFilters = {
  kinds: [],
  freshness: null,
  qualityStatuses: [],
  ownerId: null,
  tags: [],
  includeArchived: false,
  liveOnly: false,
  allStrata: false,
  entityTypes: [],
  propertyFilters: {},
};

function renderNavigation(): string {
  return renderToStaticMarkup(
    <ProjectLibraryNavigation
      projectId="project-1"
      filters={filters}
      onChange={vi.fn()}
    />,
  );
}

describe("ProjectLibraryNavigation", () => {
  beforeEach(() => {
    mocks.libraryState = { status: "loading" };
  });

  it("does not present zero counts before the exact facets arrive", () => {
    const html = renderNavigation();

    expect(html).toContain('aria-busy="true"');
    expect(html).toContain(">—</span>");
    expect(html).not.toContain(">0</span>");
  });

  it("shows exact counts after the facet request completes", () => {
    mocks.libraryState = {
      status: "ready",
      facets: [
        {
          kind: "document",
          display_name: "Document",
          display_plural: "Documents",
          count: 12,
        },
        {
          kind: "entity",
          display_name: "Entity",
          display_plural: "Entities",
          count: 30,
        },
      ],
    };

    const html = renderNavigation();

    expect(html).not.toContain('aria-busy="true"');
    expect(html).toContain(">42</span>");
    expect(html).toContain(">12</span>");
    expect(html).toContain(">30</span>");
  });
});
