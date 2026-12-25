import type { GraphEdge, GraphNode, LegendEntry } from "./types";

const SHAPE_SEQUENCE = [
  "circle",
  "square",
  "triangle",
  "diamond",
  "hexagon",
  "pentagon",
  "star",
] as const;

export type Shape = (typeof SHAPE_SEQUENCE)[number];

export function shapeForKey(key: string): Shape {
  let hash = 0;
  for (let i = 0; i < key.length; i++) {
    hash = (hash * 31 + key.charCodeAt(i)) | 0;
  }
  return SHAPE_SEQUENCE[Math.abs(hash) % SHAPE_SEQUENCE.length];
}

export function drawShape(
  ctx: CanvasRenderingContext2D,
  shape: string,
  x: number,
  y: number,
  size: number,
): void {
  ctx.beginPath();
  switch (shape) {
    case "square":
      ctx.rect(x - size, y - size, size * 2, size * 2);
      break;
    case "triangle":
      ctx.moveTo(x, y - size);
      ctx.lineTo(x + size * 0.866, y + size * 0.5);
      ctx.lineTo(x - size * 0.866, y + size * 0.5);
      ctx.closePath();
      break;
    case "diamond":
      ctx.moveTo(x, y - size);
      ctx.lineTo(x + size, y);
      ctx.lineTo(x, y + size);
      ctx.lineTo(x - size, y);
      ctx.closePath();
      break;
    case "hexagon":
      for (let i = 0; i < 6; i++) {
        const angle = (i * Math.PI) / 3;
        const px = x + size * Math.cos(angle);
        const py = y + size * Math.sin(angle);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      break;
    case "pentagon":
      for (let i = 0; i < 5; i++) {
        const angle = (i * 2 * Math.PI) / 5 - Math.PI / 2;
        const px = x + size * Math.cos(angle);
        const py = y + size * Math.sin(angle);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      break;
    case "star":
      for (let i = 0; i < 10; i++) {
        const angle = (i * Math.PI) / 5 - Math.PI / 2;
        const r = i % 2 === 0 ? size : size * 0.5;
        const px = x + r * Math.cos(angle);
        const py = y + r * Math.sin(angle);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      break;
    case "circle":
    default:
      ctx.arc(x, y, size, 0, 2 * Math.PI);
      break;
  }
  ctx.fill();
}

/**
 * Bucket nodes by ``entity_type`` for the legend. Color per bucket
 * comes from the first node observed in that bucket; if the caller
 * colors by a non-type dimension (e.g. community) the legend still
 * reads one color per type, which matches how the key is defined.
 */
export function buildLegendEntries(nodes: GraphNode[]): LegendEntry[] {
  const byKey = new Map<string, LegendEntry>();
  for (const n of nodes) {
    const key = n.entity_type || "unknown";
    const existing = byKey.get(key);
    if (existing) existing.count++;
    else
      byKey.set(key, {
        key,
        label: key,
        color: n.color ?? "#6366f1",
        count: 1,
      });
  }
  return Array.from(byKey.values()).sort((a, b) => b.count - a.count);
}

/**
 * Pure client-side equivalent of the live ontology graph endpoint's
 * filter pipeline, applied to a frozen entity-graph publication
 * payload. The publication ships with the same node + edge shape
 * the live API returns (``serialise_entity_graph`` server-side), so
 * the same filter semantics apply — but the live endpoint runs the
 * filters in Postgres, while a frozen snapshot has to do them in JS.
 *
 * Filter precedence:
 *   1. ``entity_types`` + ``min_mention_count`` keep matching nodes.
 *   2. ``relationship_types`` keep matching edges.
 *   3. ``center_entity_ids`` + ``hops`` BFS from every center on the
 *      surviving edge set.
 *   4. Drop orphan edges (endpoint missing from kept nodes).
 *   5. Optional ``max_nodes`` caps the surviving nodes by PageRank desc.
 *   6. Re-prune edges to the capped node set.
 *
 * Returns ``meta`` so the filter panel can show type / relationship
 * counts that reflect the unfiltered snapshot — matching the live
 * ontology UX where the side panel always lists every available
 * type with a count.
 */
export function filterEntityPayload(
  rawNodes: GraphNode[],
  rawEdges: GraphEdge[],
  filters: {
    entity_types: string[];
    relationship_types: string[];
    min_mention_count: number;
    max_nodes: number | null;
    center_entity_ids: readonly string[];
    hops: number;
  },
): {
  nodes: GraphNode[];
  edges: GraphEdge[];
  meta: {
    total_entities: number;
    total_relationships: number;
    returned_nodes: number;
    returned_edges: number;
    communities_detected: number;
    type_counts: Record<string, number>;
    relationship_type_counts: Record<string, number>;
  };
} {
  // Aggregate counts over the full payload — the side panel uses
  // these to enumerate available filter buckets, so they must reflect
  // the snapshot, not the post-filter slice.
  const type_counts: Record<string, number> = {};
  for (const n of rawNodes) {
    const k = n.entity_type || "unknown";
    type_counts[k] = (type_counts[k] ?? 0) + 1;
  }
  const relationship_type_counts: Record<string, number> = {};
  for (const e of rawEdges) {
    const k = e.relationship_type || "unknown";
    relationship_type_counts[k] = (relationship_type_counts[k] ?? 0) + 1;
  }
  const communities = new Set<number>();
  for (const n of rawNodes) communities.add(n.metrics.community);

  const typeFilter = new Set(filters.entity_types);
  const relFilter = new Set(filters.relationship_types);

  const passesNode = (n: GraphNode): boolean => {
    if (typeFilter.size > 0 && !typeFilter.has(n.entity_type)) return false;
    if (n.mention_count < filters.min_mention_count) return false;
    return true;
  };
  const passesEdge = (e: GraphEdge): boolean => {
    if (relFilter.size > 0 && !relFilter.has(e.relationship_type)) return false;
    return true;
  };

  let keptNodes = rawNodes.filter(passesNode);
  let keptEdges = rawEdges.filter(passesEdge);

  if (filters.center_entity_ids.length > 0) {
    const hops = Math.max(0, filters.hops);
    const candidateIds = new Set(keptNodes.map((n) => n.id));
    const seeds = filters.center_entity_ids.filter((id) =>
      candidateIds.has(id),
    );
    if (seeds.length > 0) {
      const adjacency = new Map<string, Set<string>>();
      for (const e of keptEdges) {
        const s = String(e.source);
        const t = String(e.target);
        if (!candidateIds.has(s) || !candidateIds.has(t)) continue;
        if (!adjacency.has(s)) adjacency.set(s, new Set());
        if (!adjacency.has(t)) adjacency.set(t, new Set());
        adjacency.get(s)!.add(t);
        adjacency.get(t)!.add(s);
      }
      const reachable = new Set<string>(seeds);
      let frontier: string[] = [...seeds];
      for (let depth = 0; depth < hops && frontier.length > 0; depth += 1) {
        const next: string[] = [];
        for (const id of frontier) {
          const nbrs = adjacency.get(id);
          if (!nbrs) continue;
          for (const nbr of nbrs) {
            if (!reachable.has(nbr)) {
              reachable.add(nbr);
              next.push(nbr);
            }
          }
        }
        frontier = next;
      }
      keptNodes = keptNodes.filter((n) => reachable.has(n.id));
    } else {
      // Center isn't in the surviving set (other filters dropped it);
      // returning an empty slice is more honest than silently ignoring
      // the center request.
      keptNodes = [];
    }
  }

  let keptIds = new Set(keptNodes.map((n) => n.id));
  keptEdges = keptEdges.filter(
    (e) => keptIds.has(String(e.source)) && keptIds.has(String(e.target)),
  );

  if (
    filters.max_nodes !== null &&
    filters.max_nodes > 0 &&
    keptNodes.length > filters.max_nodes
  ) {
    // Match the backend's ranking: top N by PageRank. A frozen
    // snapshot's metrics were computed at publish time so they're
    // stable across loads.
    keptNodes = [...keptNodes]
      .sort((a, b) => (b.metrics.pagerank ?? 0) - (a.metrics.pagerank ?? 0))
      .slice(0, filters.max_nodes);
    keptIds = new Set(keptNodes.map((n) => n.id));
    keptEdges = keptEdges.filter(
      (e) => keptIds.has(String(e.source)) && keptIds.has(String(e.target)),
    );
  }

  return {
    nodes: keptNodes,
    edges: keptEdges,
    meta: {
      total_entities: rawNodes.length,
      total_relationships: rawEdges.length,
      returned_nodes: keptNodes.length,
      returned_edges: keptEdges.length,
      communities_detected: communities.size,
      type_counts,
      relationship_type_counts,
    },
  };
}
