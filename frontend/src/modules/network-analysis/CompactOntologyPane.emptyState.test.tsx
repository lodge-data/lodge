/**
 * The relational pane's empty state, rendered by the pane itself.
 *
 * A focused country under a hazards-only type filter comes back from the
 * server as ``center_missing`` with no nodes. The pane used to render that as
 * "No ontology data in this project yet." over a 60k-entity project. The
 * data hook is the real one with its settled answer overridden, because a
 * static render runs no effects and would otherwise stop at the spinner.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { CompactOntologyPane } from "./CompactOntologyPane";
import { NetworkPaneViewModeContext } from "./paneViewModeContext";
import { useGeoTemporalController } from "./geo/useGeoTemporalController";
import type { GraphMeta, NetworkFilters } from "./types";

const PROJECT_ID = "11111111-1111-1111-1111-111111111111";

vi.mock("@/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/client")>();
  return {
    ...actual,
    apiFetch: vi.fn(() => new Promise(() => {})),
    apiFetchCachedArrayBufferResult: vi.fn(() => new Promise(() => {})),
  };
});

// The relational canvas pulls in react-force-graph, which touches ``window``
// at import time. Stubbed so the module graph loads under the node runner,
// and so "the relational canvas is not mounted" is directly observable.
vi.mock("./NetworkCanvas", () => ({
  NetworkCanvas: () => <div data-testid="relational-network-canvas" />,
}));

vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({ activeProjectId: PROJECT_ID }),
}));

vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      user_id: "22222222-2222-2222-2222-222222222222",
      display_name: "Map Operator",
      email: "operator@example.com",
    },
  }),
}));

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return { ...actual, useParams: () => ({ projectId: PROJECT_ID }) };
});

vi.mock("@/modules/lineage/usePickMode", () => ({
  usePickMode: () => null,
}));

const IRAN = "bbbbbbbb-0000-4000-8000-000000000001";

const settled: { meta: GraphMeta | null; filters: Partial<NetworkFilters>; loading: boolean } = {
  meta: null,
  filters: {},
  loading: false,
};

vi.mock("./useNetworkData", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./useNetworkData")>();
  return {
    ...actual,
    useNetworkData: (...args: Parameters<typeof actual.useNetworkData>) => {
      const data = actual.useNetworkData(...args);
      return {
        ...data,
        loading: settled.loading,
        meta: settled.meta,
        filters: { ...data.filters, ...settled.filters },
      };
    },
  };
});

function renderRelationalPane(loading = false): string {
  settled.loading = loading;
  function TestPane() {
    const temporal = useGeoTemporalController();
    return <CompactOntologyPane isActive temporal={temporal} />;
  }
  return renderToStaticMarkup(
    <MemoryRouter>
      <NetworkPaneViewModeContext.Provider value="relational">
        <TestPane />
      </NetworkPaneViewModeContext.Provider>
    </MemoryRouter>,
  );
}

describe("CompactOntologyPane relational empty state", () => {
  it("says the focus was filtered out instead of calling the project empty", () => {
    settled.filters = {
      entity_types: ["natural_hazard"],
      center_entity_ids: [IRAN],
    };
    settled.meta = {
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
        center_missing: true,
      },
    };

    const markup = renderRelationalPane();

    expect(markup).toContain('data-cause="focus_excluded"');
    expect(markup).toContain("Show all types");
    expect(markup).not.toContain("No ontology data in this project yet.");
  });

  it("keeps the empty-project copy for an unfiltered empty project", () => {
    settled.filters = {};
    settled.meta = null;

    const markup = renderRelationalPane();

    expect(markup).toContain('data-cause="no_data"');
    expect(markup).toContain("No ontology data in this project yet.");
  });
});


it("keeps entity search available while the graph is preparing", () => {
  settled.filters = {};
  settled.meta = null;
  expect(renderRelationalPane(true)).toContain('data-testid="graph-search"');
});

it("keeps entity search available when the filtered graph has no nodes", () => {
  settled.filters = { entity_types: ["natural_hazard"], center_entity_ids: [IRAN] };
  settled.meta = null;
  expect(renderRelationalPane()).toContain('data-testid="graph-search"');
});
