import type { GraphMeta, NetworkFilters } from "./types";

export const NETWORK_NODE_WINDOW_OPTIONS = [
  100, 250, 500, 1_000, 2_000, 5_000, 10_000, 25_000, 50_000, 100_000,
] as const;

// Render ceilings, by renderer. The GPU path scales to the API's response
// ceiling; the in-browser force fallback (stale/missing projection, or
// entity-type shape mode) must stay small or it locks up the tab. The window
// selector is built from whichever ceiling is active, so the user can never
// request a window the active renderer cannot draw.
export const FORCE_RENDER_MAX_NODES = 5_000;
// Keep the browser-side object graph bounded. Larger projections stay usable
// through ranked windows, viewport streaming, search, and focused expansion.
export const GPU_RENDER_MAX_NODES = 100_000;
// Start at the GPU ceiling so the first "larger window" interaction is already
// resident. The projection itself can exceed a million nodes; the bounded
// 100k window remains the in-browser draw ceiling.
//
// The geographic pane's first request is the whole world at this budget, and
// the projection recompute builds exactly that artifact ahead of time
// (GEO_WORLD_WINDOW_MAX_NODES in backend/core/network/projections/binary/
// constants.py). Changing this value without changing that one turns every
// first map read back into a build.
export const DEFAULT_NETWORK_NODE_WINDOW = GPU_RENDER_MAX_NODES;

const MIN_EDGE_WINDOW = 1_000;
const EDGE_WINDOW_PER_NODE = 12;
const MAX_EDGE_WINDOW = 200_000;
const FOCUS_WINDOW_HOPS = 1;

export function focusWindowPatch(
  nodeId: string,
): Pick<NetworkFilters, "center_entity_ids" | "hops"> {
  return { center_entity_ids: [nodeId], hops: FOCUS_WINDOW_HOPS };
}

export function shouldLoadFocusWindow(
  renderedNodeIds: ReadonlySet<string>,
  nodeId: string,
): boolean {
  return !renderedNodeIds.has(nodeId);
}

export function edgeWindowForNodeBudget(maxNodes: number): number {
  return Math.min(
    MAX_EDGE_WINDOW,
    Math.max(MIN_EDGE_WINDOW, maxNodes * EDGE_WINDOW_PER_NODE),
  );
}

/** Preset window sizes the active renderer can actually draw (<= ceiling). */
export function nodeWindowOptions(ceiling: number): number[] {
  return NETWORK_NODE_WINDOW_OPTIONS.filter((option) => option <= ceiling);
}

/** Next larger preset the active renderer can draw, or null if at the top. */
export function nextNodeWindowSize(
  current: number,
  ceiling: number,
): number | null {
  const next = NETWORK_NODE_WINDOW_OPTIONS.find(
    (option) => option > current && option <= ceiling,
  );
  return next ?? null;
}

export function hiddenWindowCounts(
  meta: GraphMeta | null,
  renderedNodes: number,
  renderedEdges: number,
): { nodes: number; edges: number } {
  if (!meta) return { nodes: 0, edges: 0 };
  return {
    nodes: Math.max(0, meta.total_entities - renderedNodes),
    edges: Math.max(0, meta.total_relationships - renderedEdges),
  };
}

export function hasUnrenderedProjectionNodes(
  meta: GraphMeta | null,
  renderedNodes: number,
): boolean {
  if (!meta) return false;
  return (
    renderedNodes < meta.total_entities ||
    meta.graph_window?.has_more_nodes === true
  );
}

export function canLoadFullProjectionArtifact(
  meta: GraphMeta | null,
  renderedNodes: number,
  rendererCanUseProjectionArtifact: boolean,
): boolean {
  return (
    rendererCanUseProjectionArtifact &&
    meta?.graph_projection?.status === "fresh" &&
    hasUnrenderedProjectionNodes(meta, renderedNodes)
  );
}
