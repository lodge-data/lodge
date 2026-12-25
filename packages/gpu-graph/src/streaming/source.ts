/**
 * Data sources: where a streamed graph gets its windows from.
 *
 * A window is the answer to one question: "which nodes matter most inside this
 * box, up to this many?" Importance is the layout's ``lodRank`` (0 is the most
 * important node in the whole graph), computed once when the layout is
 * precomputed. Ranking globally rather than per box is what keeps a pan
 * coherent: a hub visible in one window is still visible in the next one that
 * contains it, because nothing about its rank depended on the box.
 *
 * Any backend can implement ``GraphWindowSource``. A SQL server answers it
 * with ``WHERE x BETWEEN .. AND y BETWEEN .. ORDER BY lod_rank LIMIT n``;
 * ``createInMemoryWindowSource`` answers it from typed arrays in the browser.
 */

import { boundsOfPositions, type ViewportBounds } from "../bounds.ts";

/** One streamed window. Edge endpoints index into THIS window's nodes. */
export interface GraphWindow {
  nodeCount: number;
  /** Stable node ids, so a node can be followed across windows. */
  ids: Uint32Array;
  /** x, y per node in layout coordinates. */
  positions: Float32Array;
  /** World-space radius per node. Derived from degree when absent. */
  radii?: Float32Array;
  /** RGBA bytes per node. Takes precedence over ``categories``. */
  colors?: Uint8Array | Uint8ClampedArray;
  /** Palette index per node. */
  categories?: Uint8Array | Uint16Array;
  /** Display label for a window-local node index, or ``null`` for none. */
  labelAt?: (index: number) => string | null;
  edgeCount: number;
  /** Source and target window-local indices, two per edge. */
  edges: Uint32Array;
  /** True when the box held more nodes than the budget allowed. */
  hasMore: boolean;
}

export interface GraphWindowRequest {
  bounds: ViewportBounds;
  maxNodes: number;
  maxEdges: number;
  signal?: AbortSignal;
}

export interface GraphWindowSource {
  /** The whole layout's extent, for the first fit. ``null`` for an empty
   *  graph. */
  extent(): Promise<ViewportBounds | null>;
  /** The ``maxNodes`` lowest-``lodRank`` nodes inside ``bounds`` and the edges
   *  among them, at most ``maxEdges``. Must reject with an ``AbortError`` when
   *  ``signal`` aborts. */
  fetchWindow(request: GraphWindowRequest): Promise<GraphWindow>;
}

/** A whole laid-out graph held in memory. Edge endpoints are node indices. */
export interface StaticGraph {
  nodeCount: number;
  ids: Uint32Array;
  positions: Float32Array;
  /** 0 is the most important node. Ties are broken by node index. */
  lodRank: Uint32Array;
  radii?: Float32Array;
  colors?: Uint8Array | Uint8ClampedArray;
  categories?: Uint8Array | Uint16Array;
  labelAt?: (index: number) => string | null;
  edgeCount: number;
  edges: Uint32Array;
}

function abortError(): DOMException {
  return new DOMException("The window request was aborted.", "AbortError");
}

/** Node indices ordered by ascending ``lodRank``, ties by index. */
export function rankOrder(graph: Pick<StaticGraph, "nodeCount" | "lodRank">) {
  const order = new Uint32Array(graph.nodeCount);
  for (let index = 0; index < graph.nodeCount; index += 1) order[index] = index;
  order.sort(
    (a, b) => graph.lodRank[a] - graph.lodRank[b] || a - b,
  );
  return order;
}

interface Adjacency {
  offsets: Uint32Array;
  /** Edge index per adjacency slot. */
  edgeIds: Uint32Array;
}

function buildAdjacency(graph: StaticGraph): Adjacency {
  const offsets = new Uint32Array(graph.nodeCount + 1);
  for (let edge = 0; edge < graph.edgeCount; edge += 1) {
    offsets[graph.edges[edge * 2] + 1] += 1;
    offsets[graph.edges[edge * 2 + 1] + 1] += 1;
  }
  for (let node = 0; node < graph.nodeCount; node += 1) {
    offsets[node + 1] += offsets[node];
  }
  const cursor = offsets.slice(0, graph.nodeCount);
  const edgeIds = new Uint32Array(graph.edgeCount * 2);
  for (let edge = 0; edge < graph.edgeCount; edge += 1) {
    edgeIds[cursor[graph.edges[edge * 2]]++] = edge;
    edgeIds[cursor[graph.edges[edge * 2 + 1]]++] = edge;
  }
  return { offsets, edgeIds };
}

/**
 * Answer window requests from a graph held in memory.
 *
 * Nodes are scanned in rank order and the scan stops as soon as the budget is
 * full, so a zoomed-out view (where the top-ranked nodes are everywhere) costs
 * about ``maxNodes`` steps. A deep zoom into a sparse corner can scan the
 * whole graph: one float comparison per node, a few milliseconds at a million.
 * Edges are found through a CSR adjacency built once, visiting only the
 * selected nodes' incidences.
 */
export function createInMemoryWindowSource(
  graph: StaticGraph,
): GraphWindowSource {
  const order = rankOrder(graph);
  const adjacency = buildAdjacency(graph);
  const extent = boundsOfPositions(graph.positions, graph.nodeCount);
  // Global index to window-local index plus one; 0 means "not selected".
  // Reused across requests and cleared after each, so a request allocates
  // only its output.
  const localIndex = new Uint32Array(graph.nodeCount);

  const fetchWindow = async ({
    bounds,
    maxNodes,
    maxEdges,
    signal,
  }: GraphWindowRequest): Promise<GraphWindow> => {
    if (signal?.aborted) throw abortError();
    const budget = Math.max(0, Math.floor(maxNodes));
    const selected = new Uint32Array(Math.min(budget, graph.nodeCount));
    let count = 0;
    let hasMore = false;
    for (let rank = 0; rank < order.length; rank += 1) {
      const node = order[rank];
      const x = graph.positions[node * 2];
      const y = graph.positions[node * 2 + 1];
      if (x < bounds.minX || x > bounds.maxX) continue;
      if (y < bounds.minY || y > bounds.maxY) continue;
      if (count === budget) {
        hasMore = true;
        break;
      }
      selected[count] = node;
      count += 1;
      localIndex[node] = count;
    }

    const edgeBudget = Math.min(graph.edgeCount, Math.max(0, Math.floor(maxEdges)));
    const edgeOut = new Uint32Array(edgeBudget * 2);
    let edgeFill = 0;
    // Visit selected nodes in rank order so the most important nodes' edges
    // are kept first when the edge budget binds. Each edge is emitted from
    // its earlier-ranked endpoint only, so it is never emitted twice.
    for (let local = 0; local < count && edgeFill < edgeOut.length; local += 1) {
      const node = selected[local];
      for (
        let slot = adjacency.offsets[node];
        slot < adjacency.offsets[node + 1];
        slot += 1
      ) {
        const edge = adjacency.edgeIds[slot];
        const source = graph.edges[edge * 2];
        const target = graph.edges[edge * 2 + 1];
        const other = source === node ? target : source;
        const otherLocal = localIndex[other];
        if (otherLocal === 0 || otherLocal - 1 <= local) continue;
        edgeOut[edgeFill] = local;
        edgeOut[edgeFill + 1] = otherLocal - 1;
        edgeFill += 2;
        if (edgeFill >= edgeOut.length) break;
      }
    }

    const ids = new Uint32Array(count);
    const positions = new Float32Array(count * 2);
    const radii = graph.radii ? new Float32Array(count) : undefined;
    const colors = graph.colors ? new Uint8ClampedArray(count * 4) : undefined;
    const categories = graph.categories
      ? new (graph.categories.constructor as Uint16ArrayConstructor)(count)
      : undefined;
    for (let local = 0; local < count; local += 1) {
      const node = selected[local];
      localIndex[node] = 0;
      ids[local] = graph.ids[node];
      positions[local * 2] = graph.positions[node * 2];
      positions[local * 2 + 1] = graph.positions[node * 2 + 1];
      if (radii && graph.radii) radii[local] = graph.radii[node];
      if (colors && graph.colors) {
        colors.set(graph.colors.subarray(node * 4, node * 4 + 4), local * 4);
      }
      if (categories && graph.categories) {
        categories[local] = graph.categories[node];
      }
    }
    const globalLabelAt = graph.labelAt;
    // The closure lives as long as the window does (tiles are cached), so it
    // keeps a right-sized copy of the selection, not the budget-sized buffer.
    const chosen = globalLabelAt ? selected.slice(0, count) : null;
    const labelAt =
      globalLabelAt && chosen
        ? (local: number) => globalLabelAt(chosen[local])
        : undefined;
    // Yield once, like a network source would, so callers never depend on a
    // window arriving synchronously.
    await Promise.resolve();
    if (signal?.aborted) throw abortError();
    return {
      nodeCount: count,
      ids,
      positions,
      radii,
      colors,
      categories,
      labelAt,
      edgeCount: edgeFill / 2,
      // A right-sized copy for the same reason: the window is cached.
      edges: edgeOut.slice(0, edgeFill),
      hasMore,
    };
  };

  return {
    extent: async () => extent,
    fetchWindow,
  };
}
