import { describe, expect, it } from "vitest";
import { geoContextEntityId, geoContextTarget } from "./geoContextTarget";
import type { GeoScene } from "./geoScene";
import { GEO_TRACK_FIXES_LAYER_ID } from "./geoTracks";

const scene = { getNodeId: (index: number) => `entity-${index}` } as GeoScene;

describe("geoContextEntityId", () => {
  it("treats an empty context pick as open ground", () => {
    expect(geoContextTarget(null, scene)).toBeNull();
    expect(geoContextEntityId(undefined, scene)).toBeNull();
  });
  it("resolves moving assets and labels", () => {
    expect(geoContextEntityId({ object: { entityId: "bus-1" } }, scene)).toBe("bus-1");
    expect(geoContextEntityId({ layer: { id: "network-geo-labels" }, object: { id: "facility-1" } }, scene)).toBe("facility-1");
  });

  it("resolves a fanned spiderfy proxy to the member it stands in for", () => {
    expect(
      geoContextEntityId(
        {
          index: 0,
          layer: { id: "geo-spiderfy-proxies-points" },
          // The proxy datum names its entity, like any other mark's datum.
          object: { entityId: "entity-7" },
        },
        scene,
      ),
    ).toBe("entity-7");
  });

  it("resolves binary scene nodes without treating arbitrary overlays as entities", () => {
    expect(geoContextEntityId({ layer: { id: "network-geo-nodes-known" }, index: 2 }, scene)).toBe("entity-2");
    expect(
      geoContextEntityId(
        {
          index: 0,
          layer: {
            id: "network-geo-icon-background-facility",
            props: { data: { sceneIndices: new Int32Array([4]) } },
          },
        },
        scene,
      ),
    ).toBe("entity-4");
    expect(geoContextEntityId({ layer: { id: "geo-annotations-labels" }, index: 2 }, scene)).toBeNull();
  });

  it("addresses trajectory observations, drawn regions, and annotations directly", () => {
    const fix = {
      entityId: "bus-1",
      sourceKey: "feed",
      position: [-87.62, 41.88] as [number, number],
      epochSeconds: 42,
    };
    expect(
      geoContextTarget(
        { layer: { id: GEO_TRACK_FIXES_LAYER_ID }, object: fix },
        scene,
      ),
    ).toEqual({ kind: "track-fix", fix });

    const region = {
      id: "zone-1",
      name: "Harbor watch",
      geometry: {
        type: "Polygon" as const,
        coordinates: [[[-87.7, 41.8], [-87.6, 41.8], [-87.7, 41.8]]],
      },
      use_as_filter: false,
    };
    expect(
      geoContextTarget(
        { layer: { id: "geo-drawing-zone-outlines" }, object: region },
        scene,
      ),
    ).toEqual({ kind: "region", region });

    const annotation = {
      id: "note-1",
      kind: "point" as const,
      label: "Check gate",
      geometry: {
        type: "Point" as const,
        coordinates: [-87.62, 41.88] as [number, number],
      },
      created_at: "2026-08-12T00:00:00Z",
    };
    expect(
      geoContextTarget(
        { layer: { id: "geo-annotations-labels" }, object: annotation },
        scene,
      ),
    ).toEqual({ kind: "annotation", annotation });
  });
});
