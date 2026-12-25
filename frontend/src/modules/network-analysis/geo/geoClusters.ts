/**
 * Point clustering for the geographic pane.
 *
 * A metro with four thousand facilities in it draws four thousand overlapping
 * discs, and the operator learns nothing from the carpet except that something
 * is there. Clustering answers the question the carpet was standing in for --
 * how many, and where -- by replacing the overlap with one counted bubble, and
 * by leaving the entities that did NOT overlap as themselves.
 *
 * The clustering is Supercluster's: a hierarchical, radius-based pass over a
 * KD-tree, built once per level and queried by bounding box. It is used rather
 * than a grid because a grid clusters by cell membership, so two facilities a
 * hundred metres apart across a cell boundary stay separate while two at
 * opposite corners of one cell merge -- an artefact of the grid, presented as a
 * fact about the data.
 *
 * The index is built from the SCENE, not from the artifact: a node the pane's
 * filters hid has no radius, and counting it inside a bubble would make the
 * bubble disagree with the filter panel above it.
 */

import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import type { Feature, Point } from "geojson";
import Supercluster from "supercluster";

import { formatCompactNumber } from "@/lib/i18n/format";
import {
  rampColorAt,
  LABEL_FONT_FAMILY,
  LABEL_LINE_HEIGHT,
} from "@lodge-labs/gpu-graph";
import { GEO_COUNT_INK, type GeoTheme } from "./geoBasemap";
import { GEO_MAX_ZOOM } from "./geoBasemap";
import type { GeoViewportBounds } from "./geoCoordinates";
import { createGeoNodeLayer } from "./geoNodeLayers";
import type { GeoScene } from "./geoScene";
import { geoNodeDataForIndices, isNodePlaced, placedNodeIndices } from "./geoScene";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { groundMoved, groundedPosition, type GeoMarkPosition } from "./geoGround";
import type { TerrainGround } from "./useGeoTerrainElevations";

export const GEO_CLUSTER_LAYER_ID = "network-geo-clusters";
export const GEO_CLUSTER_COUNT_LAYER_ID = "network-geo-cluster-counts";
export const GEO_CLUSTER_POINT_LAYER_ID = "network-geo-cluster-points";

/**
 * How close two entities have to be, in screen pixels, to be drawn as one.
 *
 * Wider than Supercluster's default 40 on purpose: this pane's dots are up to
 * 16px across with a rim, so a 40px radius still leaves bubbles touching at the
 * zoom where clustering matters most. Narrow enough that a city and its port
 * stay two bubbles rather than one.
 */
const GEO_CLUSTER_RADIUS_PX = 56;

/** Screen radius envelope for a bubble. The floor keeps the count inside it
 *  legible; the ceiling stops a national aggregate from covering the country
 *  it summarises. */
export const GEO_CLUSTER_MIN_RADIUS_PX = 15;
export const GEO_CLUSTER_MAX_RADIUS_PX = 44;

/**
 * The count at which a bubble reaches full size and the top of the ramp.
 *
 * An ABSOLUTE ceiling, deliberately not the largest count currently on screen.
 * Scaled against the visible maximum, the same bubble would grow as the
 * operator panned away from a bigger one, so size would encode where the camera
 * is rather than how many entities are there -- and two screenshots of the same
 * city would disagree.
 */
const GEO_CLUSTER_SCALE_CEILING = 100_000;

/** Rim around a bubble, per theme. Same job as the node rim: separate the
 *  bubble from the basemap under it, which is neither dark nor light. */
const GEO_CLUSTER_RIM: Record<GeoTheme, [number, number, number, number]> = {
  dark: [7, 9, 16, 235],
  light: [255, 255, 255, 235],
};

const GEO_CLUSTER_COUNT_FONT_SIZE = 12;

/** Alpha of a bubble's fill. Short of opaque so the coastline under a bubble
 *  still places it, which is the whole reason it is on a map. */
const GEO_CLUSTER_FILL_ALPHA = 205;

interface GeoClusterPointProps {
  nodeIndex: number;
}

export type GeoClusterIndex = Supercluster<GeoClusterPointProps>;

/**
 * Index the scene's visible nodes.
 *
 * Returns null when nothing is placed, which the caller draws as an empty map
 * rather than as an empty cluster layer.
 *
 * This is the expensive call in the whole mode: Supercluster takes a GeoJSON
 * feature per point, so a 200k-node window allocates 200k objects and indexes
 * them once. That is why the caller builds it only while cluster mode is
 * selected -- the points mode must not pay for a mode it is not drawing.
 */
/**
 * Whether the pane draws cluster bubbles at all: in the pane-wide clusters
 * mode, and in points mode whenever at least one drawn type declares
 * ``render_as: cluster``. In points mode those types' dots are suppressed on
 * the promise that a bubble speaks for them; building the bubbles only in
 * clusters mode broke that promise and a layer of thousands drew nothing.
 */
export function clusterBubblesWanted(
  mapMode: string,
  clusteredNodeCount: number,
): boolean {
  return mapMode === "clusters" || clusteredNodeCount > 0;
}

/** A cluster can dissolve into individual markers at any zoom. Exclude
 * records drawn as shapes before counting, picking or expanding the cluster.
 * Use presence radii because clustered points have zero mark radius. */
export function geoClusterRows(
  scene: GeoScene,
  drawnShapes: ReadonlySet<string>,
  subset?: ReadonlySet<number>,
  heldType?: (type: string) => boolean,
  regionType?: string | null,
): number[] {
  const rows: number[] = [];
  const count = scene.nodeCount;
  for (let index = 0; index < count; index++) {
    if (!isNodePlaced(scene, index) || (subset && !subset.has(index))) continue;
    if (drawnShapes.size && drawnShapes.has(scene.getNodeId(index))) continue;
    if (heldType || regionType) {
      const type = scene.getNodeEntityType(index);
      if (type === regionType || heldType?.(type)) continue;
    }
    rows.push(index);
  }
  return rows;
}

export function buildGeoClusterIndex(
  scene: GeoScene,
  candidates: readonly number[] = placedNodeIndices(scene),
): GeoClusterIndex | null {
  const features: Array<Feature<Point, GeoClusterPointProps>> = [];
  for (const index of candidates) {
    const offset = index * 3;
    const lon = scene.nodePositions[offset];
    const lat = scene.nodePositions[offset + 1];
    if (typeof lon !== "number" || typeof lat !== "number") continue;
    features.push({
      type: "Feature",
      properties: { nodeIndex: index },
      geometry: { type: "Point", coordinates: [lon, lat] },
    });
  }
  if (features.length === 0) return null;
  const index = new Supercluster<GeoClusterPointProps>({
    radius: GEO_CLUSTER_RADIUS_PX,
    // The CAMERA's ceiling, not the tile pyramid's: what has to keep
    // clustering is every zoom an operator can reach, and the camera now goes
    // two levels past the deepest tile the proxy serves. Left at
    // Supercluster's default of 16 the last four zoom levels would silently
    // stop grouping.
    maxZoom: GEO_MAX_ZOOM,
  });
  index.load(features);
  return index;
}

export interface GeoClusterBubble {
  /** Supercluster's own id, which is what resolves the expansion zoom. */
  clusterId: number;
  /** Longitude, latitude and, once grounded, the height of the ground there. */
  position: GeoMarkPosition;
  count: number;
  radiusPx: number;
  fill: [number, number, number, number];
}

export interface GeoClusterFrame {
  bubbles: GeoClusterBubble[];
  /** Scene indices of the entities that stood alone at this zoom. They are
   *  drawn, labelled and clicked exactly as the points mode draws them. */
  singletonIndices: number[];
  /** Entities represented by bubbles. Stated in the chrome so the operator can
   *  see that aggregating did not drop anything. */
  clusteredCount: number;
}

const EMPTY_FRAME: GeoClusterFrame = {
  bubbles: [],
  singletonIndices: [],
  clusteredCount: 0,
};

/** Where a count sits on the size and colour scales. Logarithmic: counts on a
 *  map span orders of magnitude, and a linear scale spends its whole range on
 *  the one national aggregate and draws every city identically. */
function clusterScalePosition(count: number): number {
  if (!(count > 1)) return 0;
  const position =
    Math.log(count) / Math.log(GEO_CLUSTER_SCALE_CEILING);
  return Math.min(1, Math.max(0, position));
}

export function geoClusterRadiusPx(count: number): number {
  return (
    GEO_CLUSTER_MIN_RADIUS_PX +
    clusterScalePosition(count) *
      (GEO_CLUSTER_MAX_RADIUS_PX - GEO_CLUSTER_MIN_RADIUS_PX)
  );
}

/** Bubble fill for a count, off the shared sequential ramp.
 *
 *  The same ramp the pane already uses for every numeric magnitude, so "further
 *  along the ramp" means "more" everywhere in the product rather than meaning
 *  one thing on a coloured-by-capacity map and another on a clustered one. */
export function geoClusterFill(count: number): [number, number, number, number] {
  const [r, g, b] = rampColorAt(clusterScalePosition(count));
  return [r, g, b, GEO_CLUSTER_FILL_ALPHA];
}

/**
 * The clusters and lone entities inside ``bounds`` at ``zoom``.
 *
 * The zoom is floored because Supercluster indexes whole levels; querying with
 * a fractional zoom would round inside the library and give a different answer
 * than the caller memoized on.
 */
export function geoClusterFrame(
  index: GeoClusterIndex | null,
  bounds: GeoViewportBounds,
  zoom: number,
): GeoClusterFrame {
  if (!index) return EMPTY_FRAME;
  // Supercluster splits a box that crosses the antimeridian itself, which is
  // exactly the shape ``wrapLongitude`` produces when the camera sits on it.
  const features = index.getClusters(
    [bounds.minLon, bounds.minLat, bounds.maxLon, bounds.maxLat],
    Math.floor(zoom),
  );
  const bubbles: GeoClusterBubble[] = [];
  const singletonIndices: number[] = [];
  let clusteredCount = 0;
  for (const feature of features) {
    const [lon, lat] = feature.geometry.coordinates;
    if (typeof lon !== "number" || typeof lat !== "number") continue;
    const properties = feature.properties;
    if ("cluster" in properties && properties.cluster) {
      const count = properties.point_count;
      clusteredCount += count;
      bubbles.push({
        clusterId: properties.cluster_id,
        position: [lon, lat],
        count,
        radiusPx: geoClusterRadiusPx(count),
        fill: geoClusterFill(count),
      });
      continue;
    }
    singletonIndices.push(properties.nodeIndex);
  }
  return { bubbles, singletonIndices, clusteredCount };
}

/**
 * The zoom at which a bubble breaks apart, and the point to centre on.
 *
 * Returns null when the id is not in this index -- which happens when the
 * artifact reloaded between the click and the handler -- so the caller can
 * leave the camera alone instead of flying somewhere arbitrary.
 */
export function geoClusterExpansion(
  index: GeoClusterIndex | null,
  clusterId: number,
): number | null {
  if (!index) return null;
  try {
    return index.getClusterExpansionZoom(clusterId);
  } catch {
    return null;
  }
}

/** A bubble no zoom can open, with the members it stands for. */
export interface GeoStuckCluster {
  clusterId: number;
  position: GeoMarkPosition;
  nodeIndices: number[];
}

/**
 * Take out of a frame the bubbles that would never split.
 *
 * Supercluster answers an expansion zoom past ``maxZoom`` for members that
 * share one coordinate (an aftershock swarm reported at the same point, a
 * depot's five sensors): pushing the camera in only ever redraws the same
 * count. In points mode those bubbles are handed back as ``stuck`` so the
 * caller can fan their members out instead of drawing a disc the operator
 * can zoom at forever. A bubble whose leaves cannot be read stays a bubble.
 */
export function partitionStuckClusters(
  index: GeoClusterIndex | null,
  frame: GeoClusterFrame,
  maxZoom: number = GEO_MAX_ZOOM,
): { frame: GeoClusterFrame; stuck: GeoStuckCluster[] } {
  if (!index || frame.bubbles.length === 0) return { frame, stuck: [] };
  const stuck: GeoStuckCluster[] = [];
  const bubbles: GeoClusterBubble[] = [];
  let clusteredCount = frame.clusteredCount;
  for (const bubble of frame.bubbles) {
    const zoom = geoClusterExpansion(index, bubble.clusterId);
    if (zoom != null && zoom > maxZoom) {
      let nodeIndices: number[] = [];
      try {
        nodeIndices = index
          .getLeaves(bubble.clusterId, Infinity as unknown as number)
          .map((leaf) => leaf.properties.nodeIndex);
      } catch {
        nodeIndices = [];
      }
      if (nodeIndices.length >= 2) {
        stuck.push({ clusterId: bubble.clusterId, position: bubble.position, nodeIndices });
        clusteredCount -= nodeIndices.length;
        continue;
      }
    }
    bubbles.push(bubble);
  }
  if (stuck.length === 0) return { frame, stuck };
  return {
    frame: { bubbles, singletonIndices: frame.singletonIndices, clusteredCount },
    stuck,
  };
}

/**
 * Count text for a bubble.
 *
 * Compact because it is drawn INSIDE a disc at most 88px across: "1,284,003"
 * does not fit, and rounding a number the legend explains beats truncating one.
 * Through the shared i18n formatter so a cluster count localises like every
 * other compact count in the product rather than being the one place that
 * hard-codes an English "k".
 *
 * The fraction digit is dropped only where the integer part already carries
 * two or three of its own -- "48.1K" is five glyphs where "48K" is three, and
 * the disc is the constraint. It is kept either side of that band, because
 * "1M" for anything between a million and a million and a half is a rounding
 * an operator cannot see happening.
 */
export function geoCountText(count: number): string {
  const crowded = count >= 10_000 && count < 1_000_000;
  return formatCompactNumber(count, undefined, {
    maximumFractionDigits: crowded ? 0 : 1,
  });
}

export interface GeoClusterLayerArgs {
  frame: GeoClusterFrame;
  scene: GeoScene;
  theme: GeoTheme;
  /** Fired with the cluster's id and centre. The caller owns the camera. */
  onExpandCluster?: (clusterId: number, position: GeoMarkPosition) => void;
  /** Fired for a lone entity, which is a selection exactly as in points mode. */
  onSelectNode?: (nodeIndex: number) => void;
  /** Same multiplier the points mode applies; a facility that stands alone
   *  here must match its points-mode size. */
  radiusScale?: number;
}

/**
 * Bubbles, their counts, and the entities that stood alone.
 *
 * The singletons are copied out of the scene's own buffers, so a lone facility
 * is drawn in the colour, size and rim the points mode would have given it.
 * Rebuilding them from a second colour path is how the two modes would start
 * disagreeing about what colour an entity is.
 */
export function createGeoClusterLayers({
  frame,
  scene,
  theme,
  onExpandCluster,
  onSelectNode,
  radiusScale = 1,
}: GeoClusterLayerArgs) {
  const layers = [];
  // A clustered type's marks are suppressed in points mode on the promise
  // that the bubbles speak for them; a member that stands alone at this zoom
  // is that promise being kept, so it takes its presence radius, not the
  // suppressed mark radius of zero that emptied the map at street zoom.
  const singletonData = geoNodeDataForIndices(scene, frame.singletonIndices, "presence");
  if (singletonData.length > 0) {
    // Through the points mode's own layer builder, not a second one configured
    // to match: a facility that stands alone here and joins a bubble one zoom
    // in has to look the same either way, and two literal prop lists agree
    // only until someone adds a prop to one of them.
    layers.push(
      createGeoNodeLayer({
        scene,
        id: GEO_CLUSTER_POINT_LAYER_ID,
        data: singletonData,
        radiusScale,
        // The layer reports its own row index; the frame says which scene node
        // that row was copied from.
        onClick: onSelectNode
          ? (row) => {
              const nodeIndex = frame.singletonIndices[row];
              if (nodeIndex !== undefined) onSelectNode(nodeIndex);
            }
          : undefined,
      }),
    );
  }

  if (frame.bubbles.length > 0) {
    layers.push(
      new ScatterplotLayer<GeoClusterBubble>({
        id: GEO_CLUSTER_LAYER_ID,
        data: frame.bubbles,
        coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
        radiusUnits: "pixels",
        lineWidthUnits: "pixels",
        // A count bubble is a reading about a place, not a thing standing at
        // it, so it faces the camera rather than lying in the ground plane. A
        // flat bubble would also make its radius -- which encodes the count --
        // depend on where up the frame it fell.
        billboard: true,
        parameters: GEO_OVERLAY_PARAMETERS,
        filled: true,
        stroked: true,
        getPosition: (bubble) => bubble.position,
        getRadius: (bubble) => bubble.radiusPx,
        getFillColor: (bubble) => bubble.fill,
        getLineColor: GEO_CLUSTER_RIM[theme],
        getLineWidth: 1.5,
        pickable: Boolean(onExpandCluster),
        onClick: onExpandCluster
          ? (info) => {
              const bubble = info.object;
              if (bubble) {
                onExpandCluster(bubble.clusterId, bubble.position);
              }
            }
          : undefined,
      }),
    );
    layers.push(
      new TextLayer<GeoClusterBubble>({
        id: GEO_CLUSTER_COUNT_LAYER_ID,
        data: frame.bubbles,
        coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
        getPosition: (bubble) => bubble.position,
        getText: (bubble) => geoCountText(bubble.count),
        getColor: GEO_COUNT_INK[theme].ink,
        getSize: GEO_CLUSTER_COUNT_FONT_SIZE,
        fontFamily: LABEL_FONT_FAMILY,
        lineHeight: LABEL_LINE_HEIGHT,
        sizeUnits: "pixels",
        characterSet: "auto",
        fontSettings: { sdf: true, fontSize: 64, buffer: 8, radius: 12 },
        outlineWidth: 3,
        outlineColor: GEO_COUNT_INK[theme].halo,
        getTextAnchor: "middle",
        getAlignmentBaseline: "center",
        // Faces the camera with the bubble it sits inside; flat, it would
        // slide off the disc the moment the camera tilted.
        billboard: true,
        parameters: GEO_OVERLAY_PARAMETERS,
        // The bubble under it takes the click; a pickable label on top would
        // swallow the expansion gesture wherever the count happens to be.
        pickable: false,
      }),
    );
  }

  return layers;
}

/**
 * The frame with every bubble on the drawn ground under it, or on ``fallback``
 * while the mesh cannot answer. When ``previous`` is the same frame already
 * grounded and no bubble moved more than the tolerance, ``previous`` itself is
 * returned: the caller's layer stack keys on identity, and a settle that moved
 * nothing must not rebuild it.
 */
export function groundedClusters(
  frame: GeoClusterFrame,
  ground: TerrainGround,
  fallback: number,
  previous: GeoClusterFrame | null,
): GeoClusterFrame {
  const positions = frame.bubbles.map((bubble) =>
    groundedPosition(ground, bubble.position, fallback),
  );
  const before = previous?.bubbles.map((bubble) => bubble.position as [number, number, number]);
  if (previous && !groundMoved(before, positions)) return previous;
  return {
    ...frame,
    bubbles: frame.bubbles.map((bubble, index) => ({ ...bubble, position: positions[index]! })),
  };
}
