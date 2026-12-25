/**
 * The geographic pane's mount point.
 *
 * These assertions exist because the geographic stack once type-checked,
 * built, and passed its own unit tests while being unreachable from the
 * product: nothing rendered the canvas and nothing asked the server for the
 * geographic space. So this test starts at the pane the grid mounts and
 * checks the two links that were missing — the canvas is rendered in
 * geographic mode, and a camera move issues a ``space=lnglat`` request.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CompactOntologyPane } from "./CompactOntologyPane";
import { NetworkPaneViewModeContext } from "./paneViewModeContext";
import { useNetworkData } from "./useNetworkData";
import type { GeographicNetworkCanvasProps } from "./geo/GeographicNetworkCanvas";
import { useGeoTemporalController } from "./geo/useGeoTemporalController";

const PROJECT_ID = "11111111-1111-1111-1111-111111111111";

const binaryRequests: string[] = [];
const signals: Array<AbortSignal | null | undefined> = [];
let geoCanvasProps: GeographicNetworkCanvasProps | null = null;

vi.mock("@/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/client")>();
  return {
    ...actual,
    apiFetch: vi.fn(() => new Promise(() => {})),
    apiFetchCachedArrayBufferResult: vi.fn((path: string, init?: RequestInit) => {
      signals.push(init?.signal);
      binaryRequests.push(path);
      // Never settles: this test asserts what was asked for, and a resolved
      // artifact would need a real packed buffer to say anything more.
      return new Promise(() => {});
    }),
  };
});

// The relational canvas pulls in react-force-graph, which touches ``window``
// at import time. Stubbed so the module graph loads under the node runner,
// and so "the relational canvas is not mounted" is directly observable.
vi.mock("./NetworkCanvas", () => ({
  NetworkCanvas: () => <div data-testid="relational-network-canvas" />,
}));

vi.mock("./geo/GeographicNetworkCanvas", () => ({
  GeographicNetworkCanvas: (props: GeographicNetworkCanvasProps) => {
    geoCanvasProps = props;
    return <div data-testid="geographic-network-canvas" />;
  },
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

function renderPane(view: "relational" | "geographic"): string {
  function TestPane() {
    const temporal = useGeoTemporalController();
    return <CompactOntologyPane isActive temporal={temporal} />;
  }
  return renderToStaticMarkup(
    <MemoryRouter>
      <NetworkPaneViewModeContext.Provider value={view}>
        <TestPane />
      </NetworkPaneViewModeContext.Provider>
    </MemoryRouter>,
  );
}

describe("CompactOntologyPane in geographic mode", () => {
  beforeEach(() => {
    binaryRequests.length = 0;
    signals.length = 0;
    geoCanvasProps = null;
  });

  it("renders the geographic canvas instead of the relational one", () => {
    const markup = renderPane("geographic");

    expect(markup).toContain('data-testid="geographic-network-canvas"');
    expect(markup).not.toContain('data-testid="relational-network-canvas"');
  });

  it("puts the map's chrome in the shared surfaces, never over the canvas", () => {
    const markup = renderPane("geographic");

    // The region toolbox and the region result are rail chrome now: in a
    // four-up grid they were floating over the cell they were describing.
    // ``renderToStaticMarkup`` cannot execute a portal, so their absence from
    // the canvas markup IS the assertion.
    expect(markup).not.toContain('data-testid="geo-drawing-toolbar"');
    expect(markup).not.toContain('data-testid="geo-region-panel"');
    // And the link that keeps them reachable: the canvas is handed the
    // surfaces it portals its own placement and legend chrome into.
    expect(geoCanvasProps).not.toBeNull();
    expect("chromeSlot" in (geoCanvasProps ?? {})).toBe(true);
    expect("headerToolsSlot" in (geoCanvasProps ?? {})).toBe(true);
  });

  it("leaves the relational pane on the relational canvas", () => {
    const markup = renderPane("relational");

    expect(markup).not.toContain('data-testid="geographic-network-canvas"');
    expect(markup).not.toContain('data-testid="geo-drawing-toolbar"');
  });

  it("asks for the whole project once, whatever viewport the camera reports", async () => {
    renderPane("geographic");
    expect(geoCanvasProps?.onViewportChange).toBeTypeOf("function");

    geoCanvasProps?.onViewportChange?.(
      { minLon: -90, minLat: 42.9, maxLon: -89, maxLat: 43.3 },
      9,
    );
    await Promise.resolve();

    expect(binaryRequests).toHaveLength(1);
    const url = new URL(binaryRequests[0] ?? "", "https://lodge.test");
    expect(url.pathname).toBe("/network/graph/binary");
    expect(url.searchParams.get("space")).toBe("lnglat");
    expect(url.searchParams.get("project_id")).toBe(PROJECT_ID);
    // The world box, not the camera's: one artifact is one cache key, so the
    // map is drawn from the same bytes at every zoom and only rebuilt when the
    // data behind it changes.
    expect(Number(url.searchParams.get("min_x"))).toBeLessThanOrEqual(-179);
    expect(Number(url.searchParams.get("max_x"))).toBeGreaterThanOrEqual(179);
    expect(Number(url.searchParams.get("min_y"))).toBeLessThanOrEqual(-80);
    expect(Number(url.searchParams.get("max_y"))).toBeGreaterThanOrEqual(80);
    expect(Number(url.searchParams.get("max_nodes"))).toBeGreaterThan(0);

    // A pan to the other side of the country asks for nothing.
    geoCanvasProps?.onViewportChange?.(
      { minLon: -122.6, minLat: 37.5, maxLon: -122.2, maxLat: 37.9 },
      11,
    );
    await Promise.resolve();
    expect(binaryRequests).toHaveLength(1);
  });

  it("cancels superseded geographic reads and deduplicates the current layer", () => {
    let load!: ReturnType<typeof useNetworkData>["loadGraph"];
    function Probe() {
      load = useNetworkData(PROJECT_ID, undefined, { space: "lnglat" }).loadGraph;
      return null;
    }
    renderToStaticMarkup(<Probe />);
    for (const type of ["a", "b", "a", "a"]) void load({ entity_types: [type] });
    expect(signals.map(signal => signal?.aborted)).toEqual([true, true, false]);
  });

  it("opens on the whole world, so a geographic pane is never blank", async () => {
    // ``loadGraph`` is what the pane's mount effect calls. In the geographic
    // space it has no browse window to fall back on, so with no camera yet it
    // must still name a viewport.
    let loadGraph: (() => Promise<void>) | null = null;
    function LoadProbe() {
      loadGraph = useNetworkData(PROJECT_ID, undefined, {
        space: "lnglat",
      }).loadGraph;
      return null;
    }
    renderToStaticMarkup(<LoadProbe />);

    void (loadGraph as unknown as () => Promise<void>)();
    await Promise.resolve();

    expect(binaryRequests).toHaveLength(1);
    const url = new URL(binaryRequests[0] ?? "", "https://lodge.test");
    expect(url.searchParams.get("space")).toBe("lnglat");
    expect(url.searchParams.get("min_x")).toBe("-180");
    expect(url.searchParams.get("max_x")).toBe("180");
    expect(url.searchParams.get("min_y")).toBe("-90");
    expect(url.searchParams.get("max_y")).toBe("90");
  });

  it("asks for no geographic window from a relational pane", async () => {
    renderPane("relational");
    await Promise.resolve();

    expect(
      binaryRequests.filter((path) => path.includes("space=lnglat")),
    ).toHaveLength(0);
  });
});
