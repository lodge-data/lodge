import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { RelationalEmptyState } from "./RelationalEmptyState";
import {
  relationalEmptyActions,
  relationalEmptyCause,
} from "./relationalEmptyCause";
import type { GraphMeta, NetworkFilters } from "./types";
import { DEFAULT_FILTERS } from "./useNetworkData";

const IRAN = "bbbbbbbb-0000-4000-8000-000000000001";

// What an app with a hazards map layer sends when it focuses a country:
// the layer is the pane's type filter and the country is the center.
const FOCUSED_UNDER_LAYERS: NetworkFilters = {
  ...DEFAULT_FILTERS,
  entity_types: ["natural_hazard"],
  center_entity_ids: [IRAN],
};

function focusMeta(centerMissing: boolean): GraphMeta {
  return {
    total_entities: 49_057,
    total_relationships: 8_293,
    returned_nodes: 0,
    returned_edges: 0,
    communities_detected: 0,
    type_counts: {},
    relationship_type_counts: {},
    graph_window: {
      mode: "focus",
      max_nodes: 100_000,
      max_edges: 200_000,
      has_more_nodes: false,
      has_more_edges: false,
      center_entity_ids: [IRAN],
      hops: 1,
      center_missing: centerMissing,
    },
  };
}

describe("relationalEmptyCause", () => {
  it("names a focus the filters excluded instead of calling the project empty", () => {
    expect(
      relationalEmptyCause(focusMeta(true), FOCUSED_UNDER_LAYERS, null),
    ).toBe("focus_excluded");
  });

  it("says the filters matched nothing when a filtered window comes back empty", () => {
    expect(
      relationalEmptyCause(
        null,
        { ...DEFAULT_FILTERS, entity_types: ["satellite"] },
        null,
      ),
    ).toBe("filtered");
    expect(
      relationalEmptyCause(
        null,
        {
          ...DEFAULT_FILTERS,
          property_filters: { country: { kind: "multi", values: ["Iran"] } },
        },
        null,
      ),
    ).toBe("filtered");
  });

  it("reports a failed load as a failure, not as an empty project", () => {
    expect(
      relationalEmptyCause(null, DEFAULT_FILTERS, "Failed to load graph"),
    ).toBe("error");
  });

  it("keeps the empty-project copy for an unfiltered empty window", () => {
    expect(relationalEmptyCause(null, DEFAULT_FILTERS, null)).toBe("no_data");
  });
});

describe("relationalEmptyActions", () => {
  it("offers dropping the type filter first, then the focus", () => {
    const actions = relationalEmptyActions(
      "focus_excluded",
      FOCUSED_UNDER_LAYERS,
    );
    expect(actions.map((a) => a.overrides)).toEqual([
      { entity_types: [] },
      { center_entity_ids: [] },
    ]);
  });

  it("offers only clearing the focus when no type filter is set", () => {
    const actions = relationalEmptyActions("focus_excluded", {
      ...DEFAULT_FILTERS,
      center_entity_ids: [IRAN],
    });
    expect(actions.map((a) => a.overrides)).toEqual([
      { center_entity_ids: [] },
    ]);
  });

  it("clears every narrowing filter at once", () => {
    const [action] = relationalEmptyActions("filtered", FOCUSED_UNDER_LAYERS);
    expect(action?.overrides).toEqual({
      entity_types: [],
      relationship_types: [],
      min_mention_count: 1,
      center_entity_ids: [],
      property_filters: {},
    });
  });

  it("has nothing to offer an empty project or a failure", () => {
    expect(relationalEmptyActions("no_data", DEFAULT_FILTERS)).toEqual([]);
    expect(relationalEmptyActions("error", DEFAULT_FILTERS)).toEqual([]);
  });
});

describe("RelationalEmptyState", () => {
  it("renders the excluded-focus copy and its actions", () => {
    const markup = renderToStaticMarkup(
      <RelationalEmptyState
        meta={focusMeta(true)}
        filters={FOCUSED_UNDER_LAYERS}
        error={null}
        onReload={vi.fn()}
      />,
    );
    expect(markup).toContain('data-cause="focus_excluded"');
    expect(markup).toContain(
      "The focused entity is not in the graph under the current filters.",
    );
    expect(markup).toContain("Show all types");
    expect(markup).toContain("Clear focus");
    expect(markup).not.toContain("No ontology data in this project yet.");
  });

  it("shows the load error", () => {
    const markup = renderToStaticMarkup(
      <RelationalEmptyState
        meta={null}
        filters={DEFAULT_FILTERS}
        error="Failed to load graph"
        onReload={vi.fn()}
      />,
    );
    expect(markup).toContain("The graph could not be loaded.");
    expect(markup).toContain("Failed to load graph");
  });
});
