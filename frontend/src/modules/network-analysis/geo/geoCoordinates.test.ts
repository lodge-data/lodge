import { describe, expect, it } from "vitest";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import {
  geoFitViewState,
  geoNodeBounds,
  geoNodeLngLat,
  geoNodePositions,
  snapGeoBounds,
  viewportBounds,
  wrapLongitude,
} from "./geoCoordinates";

function float32Split(value: number): [number, number] {
  const high = new Float32Array([value])[0];
  return [high, value - high];
}

function packedGeoGraph(
  coordinates: Array<[number, number]>,
): PackedNetworkBinaryGraph {
  const count = coordinates.length;
  const nodeX = new Float32Array(count);
  const nodeY = new Float32Array(count);
  const nodeXLow = new Float32Array(count);
  const nodeYLow = new Float32Array(count);
  coordinates.forEach(([lon, lat], index) => {
    const [lonHigh, lonLow] = float32Split(lon);
    const [latHigh, latLow] = float32Split(lat);
    nodeX[index] = lonHigh;
    nodeXLow[index] = lonLow;
    nodeY[index] = latHigh;
    nodeYLow[index] = latLow;
  });
  return {
    nodeCount: count,
    edgeCount: 0,
    meta: {} as PackedNetworkBinaryGraph["meta"],
    entityTypes: ["facility"],
    relationshipTypes: [],
    interactionReady: true,
    coordinateSpace: "lnglat",
    arrays: {
      nodeX,
      nodeY,
      // No elevation for any node, which is what a project whose ground has
      // never been sampled decodes to.
      nodeZ: new Float32Array(0),
      nodeXLow,
      nodeYLow,
      nodeDegree: new Uint8Array(count),
      nodePagerank: new Float32Array(count),
      nodeBetweenness: new Float32Array(count),
      nodeCommunity: new Int16Array(count),
      nodeLodRank: new Uint32Array(count),
      nodeMentionCount: new Uint8Array(count),
      nodeSourceDocumentCount: new Uint8Array(count),
      nodeColorCode: new Uint8Array(0),
      nodeColorValue: new Float32Array(0),
      nodeEntityTypeCode: new Uint8Array(count),
      nodeValidFrom: new Float64Array(0),
      nodeValidTo: new Float64Array(0),
      edgeSourceIndex: new Uint32Array(0),
      edgeTargetIndex: new Uint32Array(0),
      edgeLodRank: new Uint32Array(0),
      edgeSourceCommunity: new Int16Array(0),
      edgeTargetCommunity: new Int16Array(0),
      edgeRelationshipTypeCode: new Uint8Array(0),
      edgeIntraCommunity: new Uint8Array(0),
      edgeValidFrom: new Float64Array(0),
      edgeValidTo: new Float64Array(0),
      edgeEvidenceClass: new Uint8Array(0),
    },
    nodeIdAt: (index) => `node-${index}`,
    nodeIndexOf: () => undefined,
    nodeLabelAt: (index) => `Node ${index}`,
    entityTypeAt: () => "facility",
    edgeIdAt: (index) => String(index),
  };
}

describe("geoNodePositions", () => {
  it("reconstructs the double the server split, not the float32 truncation", () => {
    // A longitude where float32 alone is coarser than a building footprint.
    const lon = -122.41941534;
    const lat = 37.77492961;
    const graph = packedGeoGraph([[lon, lat]]);
    const positions = geoNodePositions(graph);
    expect(positions).toBeInstanceOf(Float64Array);
    expect(positions[0]).toBeCloseTo(lon, 12);
    expect(positions[1]).toBeCloseTo(lat, 12);
    // The high part on its own is off by metres; the pair is not.
    expect(Math.abs(graph.arrays.nodeX[0] - lon)).toBeGreaterThan(1e-7);
    expect(Math.abs(positions[0] - lon)).toBeLessThan(1e-12);
  });

  it("reads a single node the same way", () => {
    const graph = packedGeoGraph([[151.20929, -33.86882]]);
    const [lon, lat] = geoNodeLngLat(graph, 0);
    expect(lon).toBeCloseTo(151.20929, 12);
    expect(lat).toBeCloseTo(-33.86882, 12);
  });
});

describe("geoNodeBounds", () => {
  it("returns null for an empty artifact rather than a world box", () => {
    expect(geoNodeBounds(packedGeoGraph([]))).toBeNull();
  });

  it("fits a cluster straddling the antimeridian to the cluster", () => {
    const bounds = geoNodeBounds(
      packedGeoGraph([
        [179, 10],
        [-179, 12],
      ]),
    );
    expect(bounds).not.toBeNull();
    // 179 to 181 (i.e. -179 unwrapped), a two degree span, not 358.
    expect(bounds!.maxLon - bounds!.minLon).toBeCloseTo(2, 6);
  });
});

describe("geoFitViewState", () => {
  it("does not divide by a zero span for a single point", () => {
    const view = geoFitViewState(
      { minLon: 10, minLat: 20, maxLon: 10, maxLat: 20 },
      { width: 800, height: 600 },
      { maxZoom: 16 },
    );
    expect(Number.isFinite(view.zoom)).toBe(true);
    expect(view.zoom).toBe(16);
    expect(view.longitude).toBeCloseTo(10, 9);
  });

  it("frames a continental box below the max zoom", () => {
    const view = geoFitViewState(
      { minLon: -125, minLat: 25, maxLon: -66, maxLat: 49 },
      { width: 1200, height: 800 },
    );
    expect(view.zoom).toBeGreaterThan(2);
    expect(view.zoom).toBeLessThan(6);
    // The middle of the box on the projected map, a little north of halfway.
    expect(view.latitude).toBeGreaterThan(37);
    expect(view.latitude).toBeLessThan(39);
  });

  it("fills a wide pane with a worldwide box instead of repeating the world", () => {
    const view = geoFitViewState(
      { minLon: -185, minLat: -43, maxLon: 32, maxLat: 52 },
      { width: 1462, height: 545 },
    );
    expect(512 * 2 ** view.zoom).toBeGreaterThan(1400);
  });
});

describe("wrapLongitude", () => {
  it("wraps a panned camera instead of rejecting it", () => {
    expect(wrapLongitude(190)).toBeCloseTo(-170, 9);
    expect(wrapLongitude(-190)).toBeCloseTo(170, 9);
    expect(wrapLongitude(-89.4)).toBeCloseTo(-89.4, 9);
  });
});

describe("viewportBounds", () => {
  it("spans the whole world at zoom 0 in a 512px viewport", () => {
    // The definition of Web Mercator zoom 0: one 512px tile is the planet.
    const bounds = viewportBounds(
      { longitude: 0, latitude: 0, zoom: 0 },
      { width: 512, height: 512 },
    );
    expect(bounds.minLon).toBeCloseTo(-180, 6);
    expect(bounds.maxLon).toBeCloseTo(180, 6);
    expect(bounds.minLat).toBeCloseTo(-90, 6);
    expect(bounds.maxLat).toBeCloseTo(90, 6);
  });

  it("reports the whole world for a viewport wider than it", () => {
    // Wrapping both edges of an over-wide box puts west east of east, which
    // every consumer reads as an antimeridian crossing and resolves to a
    // sliver -- a zoomed-out map that asks for, and clusters, almost nothing.
    const bounds = viewportBounds(
      { longitude: 40, latitude: 0, zoom: 0 },
      { width: 1600, height: 900 },
    );
    expect(bounds.minLon).toBe(-180);
    expect(bounds.maxLon).toBe(180);
  });

  it("halves the span for every zoom level", () => {
    const bounds = viewportBounds(
      { longitude: -87.62, latitude: 41.88, zoom: 3 },
      { width: 512, height: 256 },
    );
    expect(bounds.maxLon - bounds.minLon).toBeCloseTo(45, 6);
    expect(bounds.maxLat - bounds.minLat).toBeCloseTo(11.25, 6);
  });

  it("reports a wrapped box for a camera sitting on the antimeridian", () => {
    // West greater than east is the honest description of that box, and it is
    // the shape the cluster query and the window request both expect.
    const bounds = viewportBounds(
      { longitude: 179, latitude: 0, zoom: 2 },
      { width: 512, height: 512 },
    );
    expect(bounds.minLon).toBeCloseTo(134, 6);
    expect(bounds.maxLon).toBeCloseTo(-136, 6);
  });

  it("stops the box at the pole rather than reporting a latitude past it", () => {
    const bounds = viewportBounds(
      { longitude: 0, latitude: 80, zoom: 0 },
      { width: 512, height: 512 },
    );
    expect(bounds.maxLat).toBe(90);
  });
});

describe("snapGeoBounds", () => {
  it("widens a box onto the grid so a small pan asks the same question", () => {
    const cell = 360 / 2 ** (4 + 2);
    const snapped = snapGeoBounds(
      { minLon: -87.62, minLat: 41.88, maxLon: -83.05, maxLat: 43.07 },
      4,
    );
    expect(snapped.minLon).toBeLessThanOrEqual(-87.62);
    expect(snapped.maxLon).toBeGreaterThanOrEqual(-83.05);
    expect(snapped.minLon % cell).toBeCloseTo(0, 9);
    expect(snapped.maxLon % cell).toBeCloseTo(0, 9);
  });

  it("gives two nearby cameras the identical box", () => {
    // The whole point: panning inside one cell must not change the question,
    // or the answer arrives under a new identity on every frame of a drag.
    const a = snapGeoBounds(
      { minLon: -87.62, minLat: 41.88, maxLon: -83.05, maxLat: 43.07 },
      6,
    );
    const b = snapGeoBounds(
      { minLon: -87.61, minLat: 41.89, maxLon: -83.04, maxLat: 43.08 },
      6,
    );
    expect(a).toEqual(b);
  });

  it("leaves a box that crosses the antimeridian alone", () => {
    // Snapping its edges independently does not widen that box, it moves each
    // edge across the seam -- which answers for two wedges that are not the
    // ones on screen, and drops most of a world map's clusters.
    const wrapped = { minLon: 134, minLat: -50, maxLon: -136, maxLat: 60 };
    const snapped = snapGeoBounds(wrapped, 1);
    expect(snapped.minLon).toBe(134);
    expect(snapped.maxLon).toBe(-136);
  });

  it("never widens past the ends of the world", () => {
    const snapped = snapGeoBounds(
      { minLon: -179, minLat: -84, maxLon: 179, maxLat: 84 },
      0,
    );
    expect(snapped.minLon).toBe(-180);
    expect(snapped.maxLon).toBe(180);
    expect(snapped.minLat).toBe(-90);
    expect(snapped.maxLat).toBe(90);
  });
});
