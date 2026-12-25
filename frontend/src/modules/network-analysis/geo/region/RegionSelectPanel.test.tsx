import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import {
  ProjectBranchContext,
  type ProjectBranchContextValue,
} from "@/modules/branches/ProjectBranchContext";
import { RegionSelectPanel } from "./RegionSelectPanel";
import type { RegionSelectResult } from "./regionSelectApi";
import type { RegionSelection } from "./useRegionSelect";

const POLYGON = {
  type: "Polygon" as const,
  coordinates: [
    [
      [-105.2, 39.6],
      [-104.8, 39.6],
      [-104.8, 39.9],
      [-105.2, 39.9],
      [-105.2, 39.6],
    ] as [number, number][],
  ],
};

function result(overrides: Partial<RegionSelectResult> = {}): RegionSelectResult {
  return {
    entity_ids: ["a", "b", "c"],
    count: 3,
    by_type: { facility: 2, substation: 1 },
    candidate_count: 3,
    candidate_cap: 250_000,
    result_cap: 100_000,
    truncated: false,
    polygon_repaired: false,
    ...overrides,
  };
}

function selection(overrides: Partial<RegionSelection> = {}): RegionSelection {
  return {
    zoneId: "z",
    zoneName: "North yard",
    result: result(),
    projectId: "11111111-1111-1111-1111-111111111111",
    polygon: POLYGON,
    ...overrides,
  };
}

/** Only the two fields this panel reads; the rest of the context is unused. */
function withRole(canManage: boolean, node: React.ReactNode): string {
  const value = { canManage } as ProjectBranchContextValue;
  return renderToStaticMarkup(
    <ProjectBranchContext.Provider value={value}>
      {node}
    </ProjectBranchContext.Provider>,
  );
}

describe("RegionSelectPanel", () => {
  it("renders the count and the per-type breakdown", () => {
    const markup = renderToStaticMarkup(
      <RegionSelectPanel
        selection={selection()}
        pending={false}
        error={null}
        onClear={vi.fn()}
        onSelectEntities={vi.fn()}
      />,
    );
    expect(markup).toContain("North yard");
    expect(markup).toContain("3 entities in region");
    expect(markup).toContain("facility");
    expect(markup).toContain("Select in pane");
  });

  it("states truncation rather than implying a complete answer", () => {
    const markup = renderToStaticMarkup(
      <RegionSelectPanel
        selection={selection({
          zoneName: "Metro",
          result: result({
            count: 100_000,
            candidate_count: 250_000,
            truncated: true,
          }),
        })}
        pending={false}
        error={null}
        onClear={vi.fn()}
      />,
    );
    expect(markup).toContain("More entities fall in this region");
    expect(markup).toContain("250,000");
  });

  it("says when the server repaired the drawn outline", () => {
    const markup = renderToStaticMarkup(
      <RegionSelectPanel
        selection={selection({
          zoneName: "Metro",
          result: result({ polygon_repaired: true }),
        })}
        pending={false}
        error={null}
        onClear={vi.fn()}
      />,
    );
    expect(markup).toContain("crossed itself and was repaired");
  });

  it("distinguishes an empty region from a failure", () => {
    const empty = renderToStaticMarkup(
      <RegionSelectPanel
        selection={selection({
          zoneName: "Empty",
          result: result({ entity_ids: [], count: 0, by_type: {} }),
        })}
        pending={false}
        error={null}
        onClear={vi.fn()}
      />,
    );
    expect(empty).toContain("No entities fall inside this region");
    expect(empty).not.toContain("Select in pane");

    const failed = renderToStaticMarkup(
      <RegionSelectPanel
        selection={null}
        pending={false}
        error="Region select failed."
        onClear={vi.fn()}
      />,
    );
    expect(failed).toContain("Region select failed.");
  });

  it("renders nothing when there is no selection, no error and no request", () => {
    const markup = renderToStaticMarkup(
      <RegionSelectPanel selection={null} pending={false} error={null} onClear={vi.fn()} />,
    );
    expect(markup).toBe("");
  });

  it("keeps a saved space-time search visible after the live selection is gone", () => {
    const markup = renderToStaticMarkup(
      <RegionSelectPanel
        selection={null}
        pending={false}
        error={null}
        onClear={vi.fn()}
        initialSpaceTimeRunId="22222222-2222-4222-8222-222222222222"
        savedZoneName="North yard"
      />,
    );
    expect(markup).toContain("North yard");
    expect(markup).toContain("Reopening saved search");
  });

  it("offers the clip action to a role that may write", () => {
    const markup = withRole(
      true,
      <RegionSelectPanel
        selection={selection()}
        pending={false}
        error={null}
        onClear={vi.fn()}
      />,
    );
    expect(markup).toContain('data-testid="geo-region-clip-toggle"');
    expect(markup).toContain("Clip a table");
  });

  it("hides the clip action from a viewer rather than letting the server refuse", () => {
    const markup = withRole(
      false,
      <RegionSelectPanel
        selection={selection()}
        pending={false}
        error={null}
        onClear={vi.fn()}
      />,
    );
    expect(markup).not.toContain("Clip a table");
  });

  it("offers the clip even when the region caught no entities", () => {
    // Entity placements and DataTable geometry are different populations: a
    // ring with no facility in it can still cross rows of a geometry table.
    const markup = withRole(
      true,
      <RegionSelectPanel
        selection={selection({ result: result({ entity_ids: [], count: 0, by_type: {} }) })}
        pending={false}
        error={null}
        onClear={vi.fn()}
        onSelectEntities={vi.fn()}
      />,
    );
    expect(markup).toContain("Clip a table");
    expect(markup).not.toContain("Select in pane");
  });

  it("offers track history search even when no entity is there now", () => {
    const markup = renderToStaticMarkup(
      <RegionSelectPanel
        selection={selection({ result: result({ entity_ids: [], count: 0, by_type: {} }) })}
        pending={false}
        error={null}
        onClear={vi.fn()}
        timeWindow={{ startEpochSeconds: 1_786_400_000, endEpochSeconds: 1_786_486_400 }}
      />,
    );

    expect(markup).toContain("Search time window");
  });
});
