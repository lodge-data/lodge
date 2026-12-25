/**
 * What the geographic canvas draws, and what it refuses to draw.
 *
 * The refusal is the load-bearing case: rendering a projection-space artifact
 * on a map turns force-layout positions into longitudes, which is a confident,
 * legible, completely wrong map. It has to be a rendering decision, not only a
 * request-side one, because the artifact can arrive from a cache, a snapshot
 * restore, or a mode toggle that raced its own reload.
 */

import type { ComponentProps } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

// The canvas reads the app's theme, which is what the basemap, the label ink
// and the arc palette all follow. The provider itself is a browser thing
// (localStorage plus a media query) and these render to markup in node, so the
// collaborator is stubbed and the theme it reports is set per test.
let appTheme: "light" | "dark" = "dark";
vi.mock("@/providers/ThemeProvider", () => ({
  useTheme: () => ({ resolved: appTheme }),
}));

// The 3D-tiles hook talks to the proxy, which these markup renders do not.
// Stubbed so the pane's REPORTING decision can be tested directly: which
// unavailable reasons deserve space in an analyst's viewport.
let tiles3dUnavailable: string | null = null;
vi.mock("./useGeoTiles3d", () => ({
  useGeoTiles3d: () => ({
    layer: null,
    attribution: null,
    unavailable: tiles3dUnavailable,
    unavailableDetail:
      tiles3dUnavailable === "not_configured"
        ? "no 3D tileset is configured for set 'buildings'; set LODGE_TILES3D_ROOT_URL_BUILDINGS for this deployment"
        : null,
    pickNotice: null,
  }),
}));

vi.mock("./useGeoSiteModels", () => ({
  useGeoSiteModels: () => ({
    models: [],
    layers: [],
    loading: false,
    error: null,
    refresh: async () => {},
  }),
}));

vi.mock("./useGeoIconMarks", () => ({
  useGeoIconMarks: vi.fn(() => ({
    layers: null,
    discData: null,
    suppressedIndices: new Set(),
    fault: null,
    mode: "dots",
  })),
}));
vi.mock("./geoClusters", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./geoClusters")>();
  return {
    ...actual,
    geoClusterFrame: vi.fn(actual.geoClusterFrame),
    createGeoClusterLayers: vi.fn(actual.createGeoClusterLayers),
  };
});

// The zone and shape-type reads are network calls; stubbed so a test can state
// what they answered and read back what the scene was told to hold.
vi.mock("./useGeoZones", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./useGeoZones")>()),
  useGeoZones: vi.fn(() => ({ structures: null, notice: null })),
  useGeoShapeTypes: vi.fn(() => null),
}));
vi.mock("./geoScene", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./geoScene")>();
  return { ...actual, buildGeoScene: vi.fn(actual.buildGeoScene) };
});

import { GeographicNetworkCanvas } from "./GeographicNetworkCanvas";
import { useGeoShapeTypes, useGeoZones } from "./useGeoZones";
import { buildGeoScene } from "./geoScene";
import { useGeoIconMarks } from "./useGeoIconMarks";
import { createGeoClusterLayers, geoClusterFrame } from "./geoClusters";
import type { GeoMapMode } from "./geoMapMode";
import type {
  BinaryCoordinateSpace,
  PackedNetworkBinaryGraph,
} from "../network-binary-format";

const PROJECT_ID = "11111111-1111-1111-1111-111111111111";

const arrays: PackedNetworkBinaryGraph["arrays"] = {
  // Two Wisconsin facilities, packed high/low as the server sends them.
  nodeX: new Float32Array([-89.4, -87.9]),
  nodeY: new Float32Array([43.07, 43.03]),
  // Empty is the v7 shape and a legal v8 one: no elevation for any node.
  nodeZ: new Float32Array(0),
  nodeXLow: new Float32Array([0, 0]),
  nodeYLow: new Float32Array([0, 0]),
  nodeDegree: new Uint8Array([1, 1]),
  nodePagerank: new Float32Array([0.5, 0.25]),
  nodeBetweenness: new Float32Array([0, 0]),
  nodeCommunity: new Int16Array([0, 0]),
  nodeLodRank: new Uint32Array([0, 1]),
  nodeMentionCount: new Uint16Array([3, 2]),
  nodeSourceDocumentCount: new Uint8Array([1, 1]),
  nodeColorCode: new Uint8Array(0),
  nodeColorValue: new Float32Array(0),
  nodeEntityTypeCode: new Uint8Array([0, 1]),
  nodeValidFrom: new Float64Array(0),
  nodeValidTo: new Float64Array(0),
  edgeSourceIndex: new Uint32Array([0]),
  edgeTargetIndex: new Uint32Array([1]),
  edgeLodRank: new Uint32Array([0]),
  edgeSourceCommunity: new Int16Array([0]),
  edgeTargetCommunity: new Int16Array([0]),
  edgeRelationshipTypeCode: new Uint8Array([0]),
  edgeIntraCommunity: new Uint8Array([1]),
  edgeValidFrom: new Float64Array([Number.NaN]),
  edgeValidTo: new Float64Array([Number.NaN]),
  edgeEvidenceClass: new Uint8Array([1]),
};

function packedGraph(space: BinaryCoordinateSpace): PackedNetworkBinaryGraph {
  const labels = ["Badger Works", "Lakeside Plant"];
  const types = ["facility", "supplier"];
  return {
    nodeCount: 2,
    edgeCount: 1,
    meta: {
      total_entities: 3,
      total_relationships: 1,
      returned_nodes: 2,
      returned_edges: 1,
      communities_detected: 1,
      type_counts: { facility: 1, supplier: 1 },
      relationship_type_counts: { supplies: 1 },
    },
    entityTypes: types,
    relationshipTypes: ["supplies"],
    interactionReady: true,
    coordinateSpace: space,
    geoPlacementSignature: "placement-1",
    geoPlacement: { placed: 2, unplaceable: 1, byReason: { unplaced: 1 } },
    inBboxPlacedCount: 2,
    arrays,
    nodeIdAt: (index) => `node-${index}`,
    nodeIndexOf: (id) =>
      id === "node-0" ? 0 : id === "node-1" ? 1 : undefined,
    nodeLabelAt: (index) => labels[index] ?? "",
    entityTypeAt: (index) => types[arrays.nodeEntityTypeCode[index] ?? 0] ?? "",
    edgeIdAt: (index) => String(index),
  };
}

function render(
  graph: PackedNetworkBinaryGraph | null,
  mapMode: GeoMapMode = "points",
  extra: Partial<
    Pick<
      ComponentProps<typeof GeographicNetworkCanvas>,
      | "preparing"
      | "artifactRequest"
      | "loading"
      | "onRetryBuild"
      | "onSelectNode"
      | "entityTypes"
    >
  > = {},
): string {
  return renderToStaticMarkup(
    <GeographicNetworkCanvas
      projectId={PROJECT_ID}
      graph={graph}
      {...extra}
      showLabels
      showRelationships
      mapMode={mapMode}
      onMapModeChange={() => {}}
      alertResult={{
        alerts: [],
        off_map: [],
        total: 0,
        truncated: false,
        cap: 500,
        loading: false,
        failed: false,
        refresh: () => {},
      }}
      temporal={{
        startEpochSeconds: 1_700_000_000,
        endEpochSeconds: 1_700_003_600,
        playheadEpochSeconds: 1_700_003_600,
        rate: 60,
      }}
      playing={false}
      live={false}
      liveRevision={0}
    />,
  );
}

describe("GeographicNetworkCanvas", () => {
  beforeEach(() => {
    appTheme = "dark";
    tiles3dUnavailable = null;
  });

  it("sends only visible cluster singletons to the icon renderer", () => {
    vi.mocked(geoClusterFrame).mockReturnValueOnce({
      bubbles: [],
      singletonIndices: [1],
      clusteredCount: 1,
    });
    render(packedGraph("lnglat"), "clusters");
    expect(useGeoIconMarks).toHaveBeenLastCalledWith(
      expect.objectContaining({ enabled: true, indices: [1], onSelectIndex: undefined }),
    );
  });

  it("does not draw the singleton disc underneath a drawn icon", () => {
    vi.mocked(geoClusterFrame).mockReturnValueOnce({
      bubbles: [],
      singletonIndices: [0, 1],
      clusteredCount: 0,
    });
    vi.mocked(useGeoIconMarks).mockReturnValueOnce({
      layers: null,
      discData: null,
      suppressedIndices: new Set([1]),
      fault: null,
      mode: "icons",
    });
    render(packedGraph("lnglat"), "clusters");
    expect(createGeoClusterLayers).toHaveBeenLastCalledWith(
      expect.objectContaining({
        frame: expect.objectContaining({ singletonIndices: [0] }),
      }),
    );
  });

  it("makes individual icons selectable when the pane can inspect them", () => {
    render(packedGraph("lnglat"), "clusters", { onSelectNode: vi.fn() });
    expect(useGeoIconMarks).toHaveBeenLastCalledWith(
      expect.objectContaining({ onSelectIndex: expect.any(Function) }),
    );
  });

  it("says nothing about an unconfigured 3D tileset", () => {
    // A customer's own photogrammetry or CAD model is OPTIONAL, and not having
    // one is its default state rather than a fault. The pane draws the
    // basemap's real OSM buildings either way, so a permanent notice here sits
    // beside a city of 3D buildings saying 3D buildings are not configured --
    // and the server's detail overrides the carefully worded static message
    // with an environment variable name, which is a deployment instruction in
    // an analyst's viewport for a feature that is not broken.
    tiles3dUnavailable = "not_configured";
    expect(render(packedGraph("lnglat"))).not.toContain("geo-tiles3d-notice");
  });

  it("still reports a 3D tileset that was configured and is not arriving", () => {
    // The other reasons mean somebody DID configure one and it is failing.
    // Suppressing those would hide a real fault behind the fix for a false one.
    tiles3dUnavailable = "unreachable";
    expect(render(packedGraph("lnglat"))).toContain("geo-tiles3d-notice");
  });

  it("draws a geographic artifact without permanent diagnostic overlays", () => {
    const markup = render(packedGraph("lnglat"));

    expect(markup).toContain('data-testid="geographic-network-canvas"');
    // Placement coverage belongs in the side rail. Repeating it over the map
    // permanently obscures the operator's primary work surface.
    expect(markup).not.toContain('data-testid="geo-placement-badge"');
    expect(markup).not.toContain('data-testid="geo-placement-panel"');
    expect(markup).not.toContain('data-testid="geo-evidence-legend"');
  });

  it("offers the camera rather than a 3D toggle", () => {
    const markup = render(packedGraph("lnglat"));

    // The scene IS 3D; what the operator gets is where the camera stands in
    // it. There is no mode to enter, and nothing that can be structurally
    // inert the way the old extrude action was -- it pitched the camera over
    // footprints that were invented squares.
    expect(markup).toContain('data-testid="geo-camera-control"');
    expect(markup).toContain('data-testid="geo-compass"');
    expect(markup).toContain('data-testid="geo-pitch-slider"');
  });

  it("says the map is oriented north before anything rotates it", () => {
    const markup = render(packedGraph("lnglat"));

    // Rotation is the easiest camera state to enter by accident and the
    // hardest to notice, so the compass states the heading rather than only
    // offering a reset.
    expect(markup).toContain("Oriented north");
  });

  it("offers no camera control at all for an artifact it will not draw", () => {
    expect(render(packedGraph("projection"))).not.toContain(
      'data-testid="geo-camera-control"',
    );
    expect(render(null)).not.toContain('data-testid="geo-camera-control"');
  });

  it("offers the three map displays, opening on individual points", () => {
    const markup = render(packedGraph("lnglat"));

    expect(markup).toContain('data-testid="geo-map-mode-points"');
    expect(markup).toContain('data-testid="geo-map-mode-clusters"');
    expect(markup).toContain('data-testid="geo-map-mode-heat"');
    // Which mode is active is stated to assistive technology, not only in the
    // accent colour.
    const points = markup.slice(
      markup.indexOf('data-testid="geo-map-mode-points"') - 300,
      markup.indexOf('data-testid="geo-map-mode-points"'),
    );
    expect(points).toContain('aria-pressed="true"');
  });

  it("reflects the mode the pane owns rather than one of its own", () => {
    // The canvas is mounted only in the geographic view, so a mode held here
    // would be discarded every time an operator looked at the relational view
    // and came back.
    const markup = render(packedGraph("lnglat"), "heat");
    const heat = markup.slice(
      markup.indexOf('data-testid="geo-map-mode-heat"') - 300,
      markup.indexOf('data-testid="geo-map-mode-heat"'),
    );
    expect(heat).toContain('aria-pressed="true"');
  });

  it("keeps the camera reachable in an aggregate mode", () => {
    // The camera is orthogonal to what the map draws: a density surface over
    // terrain is still a 3D scene worth tilting.
    const markup = render(packedGraph("lnglat"), "heat");

    expect(markup).toContain('data-testid="geo-camera-control"');
  });

  it("offers no display switch for an artifact it will not draw", () => {
    expect(render(packedGraph("projection"))).not.toContain(
      'data-testid="geo-map-mode-control"',
    );
    expect(render(null)).not.toContain('data-testid="geo-map-mode-control"');
  });

  it("refuses to place a projection-space artifact on the map", () => {
    const markup = render(packedGraph("projection"));

    expect(markup).toContain("layout positions, not longitudes and latitudes");
    // Nothing about the artifact is reported as placement, because none of it
    // is a claim about where anything is.
    expect(markup).not.toContain('data-testid="geo-placement-panel"');
  });

  it("says a pane with no geographic projection is empty, rather than showing an empty map", () => {
    const markup = render(null);

    expect(markup).toContain("No geographic projection has been loaded");
  });

  it("overlays a spinner on the first load instead of an empty-state claim", () => {
    const markup = render(null, "points", { loading: true });

    expect(markup).toContain("animate-spin");
    expect(markup).not.toContain("No geographic projection has been loaded");
  });

  it("says the view is being built while the server prepares it, not that nothing is loaded", () => {
    // The 202 means "not yet". Reporting it as an empty project sent
    // operators to fix bindings that were fine.
    const markup = render(null, "points", {
      preparing: true,
      artifactRequest: { id: "req-1", status: "queued" },
    });

    expect(markup).toContain('data-testid="geo-preparing-notice"');
    expect(markup).toContain("animate-spin");
    expect(markup).toContain("Building this map view");
    expect(markup).not.toContain("No geographic projection has been loaded");
  });

  it("shows the server's reason when the queued build failed", () => {
    const markup = render(null, "points", {
      preparing: true,
      artifactRequest: {
        id: "req-1",
        status: "failed",
        last_error: "placement table is missing",
      },
    });

    expect(markup).toContain("This map view could not be built");
    expect(markup).toContain("placement table is missing");
    expect(markup).toContain("Diagnose and fix");
    // A failed row is terminal on the server; reloading dedupes onto it. Only
    // an explicit retry can requeue it, so without a handler none is offered.
    expect(markup).not.toContain("Retry build");
  });

  it("offers to retry a failed build only when the pane can requeue that request", () => {
    const withRequest = render(null, "points", {
      preparing: true,
      artifactRequest: { id: "req-1", status: "failed" },
      onRetryBuild: async () => {},
    });
    expect(withRequest).toContain("Retry build");

    // The server named no request to requeue, so there is nothing to retry.
    const withoutId = render(null, "points", {
      preparing: true,
      artifactRequest: { id: "", status: "failed" },
      onRetryBuild: async () => {},
    });
    expect(withoutId).not.toContain("Retry build");
  });

  it.each(["dark", "light"] as const)(
    "takes its surface from the app's %s theme rather than a colour of its own",
    (theme) => {
      // The pane used to paint itself near-black whatever the app was doing,
      // which is the mismatch an operator reads as "the map is a different
      // application". The design tokens already follow the theme, so the
      // surface is stated once and both themes get it.
      appTheme = theme;
      const markup = render(packedGraph("lnglat"));
      const container = markup.slice(
        0,
        markup.indexOf('data-testid="geographic-network-canvas"'),
      );
      expect(container).toContain("bg-background");
      expect(container).not.toContain("#09090b");
    },
  );

  describe("shape-type dot hold", () => {
    const heldTypes = () => {
      const predicate = vi.mocked(buildGeoScene).mock.lastCall?.[0].markSuppressedTypes;
      return predicate ? ["facility", "supplier"].filter(predicate) : null;
    };

    beforeEach(() => {
      vi.mocked(useGeoZones).mockImplementation(() => ({ structures: null, notice: null }));
      vi.mocked(useGeoShapeTypes).mockImplementation(() => new Set(["facility"]));
    });

    it("reads shapes and shape types as soon as the map mounts, before any graph", () => {
      render(null);
      expect(useGeoZones).toHaveBeenLastCalledWith(
        expect.objectContaining({ projectId: PROJECT_ID, enabled: true }),
      );
      expect(useGeoShapeTypes).toHaveBeenLastCalledWith({
        projectId: PROJECT_ID,
        enabled: true,
      });
    });

    it("holds the known shape types' dots while the shapes are pending", () => {
      render(packedGraph("lnglat"));
      expect(heldTypes()).toEqual(["facility"]);
    });

    it("holds nothing when the shape types are unknown or failed", () => {
      vi.mocked(useGeoShapeTypes).mockImplementation(() => null);
      render(packedGraph("lnglat"));
      expect(heldTypes()).toBeNull();
    });

    it("holds only shape types inside the pane's focus", () => {
      vi.mocked(useGeoShapeTypes).mockImplementation(() => new Set(["facility", "supplier"]));
      render(packedGraph("lnglat"), "points", { entityTypes: ["supplier"] });
      expect(heldTypes()).toEqual(["supplier"]);
    });

    it("keeps holding after the answer until it is handed to the map", () => {
      // A markup render has no map, so nothing can hand the answer over.
      vi.mocked(useGeoZones).mockImplementation(() => ({ structures: [], notice: null }));
      render(packedGraph("lnglat"));
      expect(heldTypes()).toEqual(["facility"]);
    });
  });
});

