import { useEffect, useRef, useState } from "react";
import type { MutableRefObject } from "react";
import type { Map as MapLibreMap } from "maplibre-gl";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { geoNodeLngLat } from "./geoCoordinates";
import type { GeoViewportBounds } from "./geoCoordinates";
import {
  sampleTerrainElevation,
  type TerrainElevationReader,
} from "./geoElevation";

/** How far a sample must move before the scene is rebuilt for it. */
const ELEVATION_CHANGE_METRES = 0.25;
/** Nodes visited per pass step, so one step never holds the main thread. */
const TERRAIN_SAMPLE_CHUNK = 4_000;

/** The map's own ground, or null when terrain is drawn but not loaded here. */
export interface TerrainGround {
  reader: TerrainElevationReader;
  /** Whether the map is drawing terrain at all. Flat maps have ground 0. */
  terrain: boolean;
}

/** What ``terrainGround`` reads: the map, or a test double shaped like it. */
export type TerrainGroundSource = TerrainElevationReader & {
  getTerrain?: () => unknown;
};

export function terrainGround(map: TerrainGroundSource): TerrainGround {
  return { reader: map, terrain: Boolean(map.getTerrain?.()) };
}

/**
 * The drawn ground under ``location`` in metres, or null when the mesh cannot
 * say yet. Terrain off means the ground is zero everywhere.
 */
export function groundHeightAt(
  ground: TerrainGround,
  location: [number, number],
): number | null {
  if (!ground.terrain) return 0;
  return sampleTerrainElevation(ground.reader, location);
}

export interface TerrainSampleStep {
  /** The working ground heights, written in place. */
  heights: Float32Array;
  /** Where the next step starts; 0 once a whole pass is complete. */
  nextCursor: number;
  /** Whether this step moved any height by more than the tolerance. */
  changed: boolean;
}

/**
 * One step of a pass over the nodes in view, reading each node's ground from
 * the terrain MapLibre is drawing.
 *
 * The map's own mesh is the only ground that exists on screen. A server-side
 * DEM sample is taken from finer or coarser tiles than the ones under the
 * camera, so trusting it puts a mark a few metres into a downtown street and
 * hundreds of metres above a ridge at the horizon. The mesh cannot disagree
 * with itself, so it is the authority and the server value is only the first
 * guess until a sample lands.
 *
 * Only nodes inside ``bounds`` are asked: the mesh holds no tiles for the
 * rest, and a whole-project artifact is mostly off screen.
 */
export function sampleTerrainElevationsStep(
  ground: TerrainGround,
  graph: PackedNetworkBinaryGraph,
  heights: Float32Array,
  cursor: number,
  bounds: GeoViewportBounds | null,
  chunk = TERRAIN_SAMPLE_CHUNK,
): TerrainSampleStep {
  const count = graph.nodeCount;
  const start = Math.min(cursor, count);
  let end = Math.min(count, start + chunk);
  const deadline = performance.now() + 5;
  let changed = false;
  for (let index = start; index < end; index += 1) {
    if (
      ground.terrain &&
      index > start &&
      index % 16 === 0 &&
      performance.now() >= deadline
    ) {
      end = index;
      break;
    }
    const location = geoNodeLngLat(graph, index);
    if (bounds && !inBounds(bounds, location)) continue;
    const height = groundHeightAt(ground, location);
    if (height === null) continue;
    const current = heights[index] ?? Number.NaN;
    if (
      Number.isFinite(current) &&
      Math.abs(current - height) < ELEVATION_CHANGE_METRES
    ) {
      continue;
    }
    heights[index] = height;
    changed = true;
  }
  return { heights, nextCursor: end >= count ? 0 : end, changed };
}

function inBounds(
  bounds: GeoViewportBounds,
  [lon, lat]: [number, number],
): boolean {
  if (lat < bounds.minLat || lat > bounds.maxLat) return false;
  return bounds.minLon <= bounds.maxLon
    ? lon >= bounds.minLon && lon <= bounds.maxLon
    : lon >= bounds.minLon || lon <= bounds.maxLon;
}

/** Server heights as the first guess; NaN stays unknown until the mesh answers. */
function initialHeights(graph: PackedNetworkBinaryGraph): Float32Array {
  const heights = new Float32Array(graph.nodeCount);
  heights.fill(Number.NaN);
  heights.set(
    graph.arrays.nodeZ.subarray(
      0,
      Math.min(graph.nodeCount, graph.arrays.nodeZ.length),
    ),
  );
  return heights;
}

export interface TerrainElevations {
  /** Ground height per node, or undefined before a pass over a graph has
   *  moved anything. */
  heights: Float32Array | undefined;
  /** Bumps once per completed pass, moved or not: the ground the map draws
   *  has settled and anything sampled from it directly (cluster bubbles) can
   *  ask again. */
  groundRevision: number;
}

/** The map surface the pass controller needs; a real map or a test double. */
export interface TerrainPassMap extends TerrainGroundSource {
  on: (event: "idle", handler: () => void) => unknown;
  off: (event: "idle", handler: () => void) => unknown;
  loaded: () => boolean;
}

/**
 * Sample every in-view node's ground each time the map settles.
 *
 * A pass runs only once the map is idle, never on mount. MapLibre answers a
 * missing elevation tile with 0 rather than "unknown", so a pass over a map
 * still fetching its tiles writes sea level into every node in view and then,
 * finding nothing later "changed" by more than the tolerance for nodes whose
 * server height was already 0, leaves them there. Idle is the moment every
 * tile the view needs, elevation included, has arrived; a terrain change
 * dirties the sources and ends in an idle of its own, so it needs no listener
 * (its event fires before the new tiles exist). A settle that lands while a
 * pass is still walking restarts the walk rather than being dropped, or the
 * tail of the old pass would read the new view against tiles not yet loaded.
 *
 * ``onPass`` runs after every completed pass, with the new heights when a
 * node moved and null when nothing did. Returns the teardown.
 */
export function runTerrainPasses(
  map: TerrainPassMap,
  graph: PackedNetworkBinaryGraph,
  bounds: () => GeoViewportBounds | null,
  onPass: (heights: Float32Array | null) => void,
): () => void {
  const heights = initialHeights(graph);
  let cursor = 0;
  let changedInPass = false;
  let step: ReturnType<typeof setTimeout> | null = null;

  const runStep = () => {
    step = null;
    const result = sampleTerrainElevationsStep(
      terrainGround(map),
      graph,
      heights,
      cursor,
      bounds(),
    );
    cursor = result.nextCursor;
    changedInPass ||= result.changed;
    if (cursor !== 0) {
      step = setTimeout(runStep, 0);
      return;
    }
    const moved = changedInPass;
    changedInPass = false;
    onPass(moved ? heights.slice() : null);
  };
  const startPass = () => {
    cursor = 0;
    if (step === null) runStep();
  };

  // A map that is already settled will not fire idle again on its own.
  if (map.loaded()) startPass();
  map.on("idle", startPass);
  return () => {
    if (step !== null) clearTimeout(step);
    map.off("idle", startPass);
  };
}

/**
 * Every in-view node's mark height from the terrain the map is drawing, kept
 * current as tiles arrive; see {@link runTerrainPasses} for when a pass runs.
 */
export function useGeoTerrainElevations(
  mapRef: MutableRefObject<MapLibreMap | null>,
  graph: PackedNetworkBinaryGraph | null,
  bounds: GeoViewportBounds | null,
  mapReadyToken: number,
): TerrainElevations {
  const [published, setPublished] = useState<{
    graph: PackedNetworkBinaryGraph | null;
    heights: Float32Array | undefined;
    groundRevision: number;
  }>({ graph: null, heights: undefined, groundRevision: 0 });
  const boundsRef = useRef(bounds);
  boundsRef.current = bounds;

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !graph) return;
    return runTerrainPasses(
      map,
      graph,
      () => boundsRef.current,
      (heights) =>
        setPublished((current) => ({
          graph,
          heights:
            heights ?? (current.graph === graph ? current.heights : undefined),
          groundRevision: current.groundRevision + 1,
        })),
    );
  }, [graph, mapReadyToken, mapRef]);

  return published.graph === graph
    ? { heights: published.heights, groundRevision: published.groundRevision }
    : { heights: undefined, groundRevision: published.groundRevision };
}
