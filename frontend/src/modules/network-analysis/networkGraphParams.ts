import { apiFetch } from "@/api/client";
import { serializePropertyFilterParams } from "@/lib/propertyFilterParams";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  DEFAULT_NETWORK_NODE_WINDOW,
  edgeWindowForNodeBudget,
  GPU_RENDER_MAX_NODES,
} from "./network-window";
import type { GraphResponse, NetworkFilters } from "./types";
import { expandGraphResponse } from "./networkGraphMerge";
import {
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";

const VIEWPORT_TILE_EDGE_LIMIT = 20_000;

export function graphLayerParams(projectId: string, layer: NetworkFilters["layer"]): URLSearchParams {
  const params = new URLSearchParams({ project_id: projectId });
  if (layer && layer !== "world") params.set("layer", layer);
  return params;
}

export function propertyFilterParamsEqual(
  a: NetworkFilters,
  b: NetworkFilters,
): boolean {
  const aParams = serializePropertyFilterParams(a.property_filters);
  const bParams = serializePropertyFilterParams(b.property_filters);
  return (
    aParams.length === bParams.length &&
    aParams.every((p, i) => p === bParams[i])
  );
}

/** Serialize the focus centers (repeated singular wire param) plus their
 *  hops. One writer keeps the three query builders from drifting. */
function appendCenterParams(params: URLSearchParams, f: NetworkFilters): void {
  if (f.center_entity_ids.length === 0) {
    return;
  }
  for (const id of f.center_entity_ids) {
    params.append("center_entity_id", id);
  }
  params.set("hops", String(f.hops));
}

export function filtersEqual(a: NetworkFilters, b: NetworkFilters): boolean {
  return (
    (a.layer ?? "world") === (b.layer ?? "world") &&
    a.min_mention_count === b.min_mention_count &&
    a.max_nodes === b.max_nodes &&
    a.center_entity_ids.length === b.center_entity_ids.length &&
    a.center_entity_ids.every((id, i) => id === b.center_entity_ids[i]) &&
    a.hops === b.hops &&
    a.entity_types.length === b.entity_types.length &&
    a.entity_types.every((t, i) => t === b.entity_types[i]) &&
    a.relationship_types.length === b.relationship_types.length &&
    a.relationship_types.every((t, i) => t === b.relationship_types[i]) &&
    propertyFilterParamsEqual(a, b)
  );
}

/** Build the /network/graph query string from filters (+ optional viewport
 *  bbox). Shared by the full reload (loadGraph) and viewport streaming
 *  (loadViewport) so the two never drift in how they encode a window. */
export function buildGraphParams(
  projectId: string,
  f: NetworkFilters,
  bbox?: ViewportBounds | null,
): URLSearchParams {
  const params = graphLayerParams(projectId, f.layer);
  if (f.entity_types.length > 0) {
    f.entity_types.forEach((t) => params.append("entity_types", t));
  }
  if (f.relationship_types.length > 0) {
    f.relationship_types.forEach((t) => params.append("relationship_types", t));
  }
  serializePropertyFilterParams(f.property_filters).forEach((p) =>
    params.append("prop", p),
  );
  if (f.min_mention_count > 1) {
    params.set("min_mention_count", String(f.min_mention_count));
  }
  params.set("max_nodes", String(f.max_nodes));
  params.set("max_edges", String(edgeWindowForNodeBudget(f.max_nodes)));
  if (f.max_nodes >= 10_000) {
    params.set("compact", "true");
  }
  appendCenterParams(params, f);
  if (bbox) {
    params.set("min_x", String(bbox.minX));
    params.set("min_y", String(bbox.minY));
    params.set("max_x", String(bbox.maxX));
    params.set("max_y", String(bbox.maxY));
  }
  return params;
}

/**
 * Attach the chosen colour property, and ONLY when one was chosen.
 *
 * Colouring by type or cluster reads arrays every artifact already carries, so
 * those requests must come out byte-identical to what they were before this
 * existed: no extra parameter, no extra cache-key dimension, and no re-pack of
 * a warm artifact. A named property is the one case that pays for an extra
 * packed array, and it pays for its own cache entry with it.
 */
function applyColorProperty(
  params: URLSearchParams,
  colorProperty: string | null | undefined,
): URLSearchParams {
  if (colorProperty) params.set("color_property", colorProperty);
  return params;
}

export function buildBinaryGraphParams(
  projectId: string,
  f: NetworkFilters,
  colorProperty?: string | null,
): URLSearchParams {
  const params = graphLayerParams(projectId, f.layer);
  if (f.entity_types.length > 0) {
    f.entity_types.forEach((t) => params.append("entity_types", t));
  }
  if (f.relationship_types.length > 0) {
    f.relationship_types.forEach((t) => params.append("relationship_types", t));
  }
  params.set("compact", "true");
  params.set("max_nodes", String(f.max_nodes));
  params.set("max_edges", String(edgeWindowForNodeBudget(f.max_nodes)));
  appendCenterParams(params, f);
  return applyColorProperty(params, colorProperty);
}

/**
 * Whole-world viewport, in degrees. A geographic pane's first paint uses it so
 * the pane opens showing wherever the data is instead of opening blank: the
 * camera has not moved yet, so there is no narrower box that is honest.
 * Latitude stops at the Web Mercator limit because ``MapView`` cannot frame
 * past it, and asking for latitudes no camera can show would only widen the
 * server's window for nothing.
 */
export const GEO_WORLD_VIEWPORT: ViewportBounds = {
  minX: -180,
  minY: -85.05112878,
  maxX: 180,
  maxY: 85.05112878,
};

/**
 * Build the packed geographic window request.
 *
 * Deliberately NOT ``buildBinaryGraphParams`` plus a space token. The
 * geographic artifact has exactly one shape — a bounded viewport with a node
 * budget — and the server 422s a request that omits either, so both are
 * required arguments here rather than optional extras. ``overview`` and
 * ``ids_only`` have no geographic form at all and are absent by construction.
 *
 * The entity-type / relationship-type / property filters ARE sent, because
 * the geographic route filters server-side: the packed window is cached per
 * filter set (the filters join its identity exactly like ``colorProperty``
 * does), and the viewport tile key already carries the same dimensions.
 * ``center_entity_id`` stays out: the server refuses it in the lnglat space,
 * where a hop count from a center is a statement about the graph, not the map.
 *
 * Labels ARE requested, unlike the relational artifact. A map is read by place
 * name, and the window is already bounded by the viewport and the node budget.
 *
 * ``colorProperty`` is part of the artifact's identity, not a rendering hint:
 * the server packs a different array for it, so it belongs in the URL and in
 * every tile key derived from this request.
 */
export function buildGeoBinaryGraphParams(
  projectId: string,
  f: NetworkFilters,
  bbox: ViewportBounds,
  colorProperty?: string | null,
): URLSearchParams {
  const params = graphLayerParams(projectId, f.layer);
  params.set("space", "lnglat");
  params.set("max_nodes", String(f.max_nodes));
  params.set("max_edges", String(edgeWindowForNodeBudget(f.max_nodes)));
  params.set("include_labels", "true");
  if (f.entity_types.length > 0) {
    f.entity_types.forEach((t) => params.append("entity_types", t));
  }
  if (f.relationship_types.length > 0) {
    f.relationship_types.forEach((t) => params.append("relationship_types", t));
  }
  serializePropertyFilterParams(f.property_filters).forEach((p) =>
    params.append("prop", p),
  );
  appendCenterParams(params, f);
  params.set("min_x", String(bbox.minX));
  params.set("min_y", String(bbox.minY));
  params.set("max_x", String(bbox.maxX));
  params.set("max_y", String(bbox.maxY));
  return applyColorProperty(params, colorProperty);
}

/** The first-paint aggregate. It carries no colour property: its nodes are
 *  server-side aggregates rather than entities, so there is no per-entity value
 *  to pack. The real window replaces it, with the property, moments later. */
export function buildBinaryOverviewGraphParams(
  projectId: string,
  f: NetworkFilters,
): URLSearchParams {
  const params = buildBinaryGraphParams(projectId, f);
  params.delete("max_nodes");
  params.delete("max_edges");
  params.set("overview", "true");
  return params;
}

/** The id map merged into an overview artifact. Carries ids and labels only,
 *  so it names no colour property either. */
export function buildBinaryIdsGraphParams(
  projectId: string,
  f: NetworkFilters,
): URLSearchParams {
  const params = buildBinaryGraphParams(projectId, f);
  params.delete("max_nodes");
  params.delete("max_edges");
  params.set("ids_only", "true");
  return params;
}

export function shouldUseOverviewFirstPaint(
  overrides: Partial<NetworkFilters> | undefined,
  current: PackedNetworkBinaryGraph | null,
): boolean {
  return !overrides && current === null;
}

export async function fetchGraphResponse(
  projectId: string,
  filters: NetworkFilters,
  bbox?: ViewportBounds | null,
  signal?: AbortSignal,
): Promise<GraphResponse> {
  filters = clampNetworkFilters(filters);
  const params = buildGraphParams(
    projectId,
    bbox
      ? {
          ...filters,
          max_nodes: Math.min(filters.max_nodes, 5_000),
        }
      : filters,
    bbox,
  );
  if (bbox) {
    params.set("max_edges", String(VIEWPORT_TILE_EDGE_LIMIT));
    params.set("tile", "true");
  }
  return expandGraphResponse(
    await apiFetch<GraphResponse>(`/network/graph?${params}`, { signal }),
  );
}

export function clampNetworkFilters(filters: NetworkFilters): NetworkFilters {
  const maxNodes = Math.min(
    GPU_RENDER_MAX_NODES,
    Math.max(10, Math.floor(filters.max_nodes || DEFAULT_NETWORK_NODE_WINDOW)),
  );
  if (maxNodes === filters.max_nodes) return filters;
  return { ...filters, max_nodes: maxNodes };
}

export function isWindowOnlyPatch(
  overrides: Partial<NetworkFilters> | undefined,
): boolean {
  if (!overrides) return true;
  const keys = Object.keys(overrides);
  return keys.length > 0 && keys.every((key) => key === "max_nodes");
}

export function isBinaryClientSidePatch(
  overrides: Partial<NetworkFilters> | undefined,
): boolean {
  if (!overrides) return true;
  const keys = Object.keys(overrides);
  return (
    keys.length > 0 &&
    keys.every((key) => key === "max_nodes" || key === "min_mention_count")
  );
}

export function binaryGraphSatisfiesWindow(
  graph: PackedNetworkBinaryGraph | null,
  filters: NetworkFilters,
): boolean {
  if (!graph) return false;
  const totalNodes = graph.meta.total_entities ?? graph.nodeCount;
  return graph.nodeCount >= Math.min(filters.max_nodes, totalNodes);
}

export function binaryGraphSatisfiesViewportWindow(
  graph: PackedNetworkBinaryGraph | null,
  filters: NetworkFilters,
): boolean {
  return (
    binaryGraphSatisfiesWindow(graph, filters) &&
    graph?.meta.graph_window?.has_more_edges !== true
  );
}

/** Whether any filter narrows the graph below the whole projection. */
export function hasNarrowingFilters(filters: NetworkFilters): boolean {
  return (
    filters.entity_types.length > 0 ||
    filters.relationship_types.length > 0 ||
    filters.min_mention_count > 1 ||
    filters.center_entity_ids.length > 0 ||
    serializePropertyFilterParams(filters.property_filters).length > 0
  );
}

export function canUseBinaryBrowseWindow(filters: NetworkFilters): boolean {
  return (
    filters.max_nodes >= 10_000 &&
    filters.entity_types.length === 0 &&
    filters.relationship_types.length === 0 &&
    serializePropertyFilterParams(filters.property_filters).length === 0 &&
    filters.center_entity_ids.length === 0
  );
}
