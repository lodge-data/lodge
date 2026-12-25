import { graphlib, layout } from "@dagrejs/dagre";
import type { DependencyGraphNode, DependencyGraphResponse } from "./api";

/** Every node renders at exactly this width. The display name wraps to
 * at most ``NODE_NAME_MAX_LINES`` lines and ellipsizes past that, with
 * the full name on the node's ``title``. Fixing the rendered box to the
 * box the layout reserved is what guarantees nodes never overlap. */
export const NODE_WIDTH = 260;

/** Row metrics shared by the layout and the node renderer. The node
 * component applies these exact heights so its box matches
 * ``transformNodeHeight``. */
export const NODE_BORDER_PX = 1;
export const NODE_PADDING_Y_PX = 8;
export const NODE_PADDING_X_PX = 12;
export const NODE_ROW_GAP_PX = 4;
export const NODE_BADGE_ROW_PX = 18;
export const NODE_NAME_LINE_PX = 16;
export const NODE_NAME_MAX_LINES = 2;
export const NODE_META_ROW_PX = 14;

/** Edge label box reserved in the layout. Labels render inside this box
 * (single line, ellipsis, full text on ``title``), centred on the edge. */
export const EDGE_LABEL_WIDTH = 96;
export const EDGE_LABEL_HEIGHT = 16;

/** Gap between nodes in the same layer. */
const NODE_SEP = 24;
/** Gap between parallel edge segments (and edge labels) in a layer. */
const EDGE_SEP = 12;
/** Gap between layers. dagre halves this when edges carry labels,
 * putting the label layer in the middle of each gap. */
const RANK_SEP = 96;
const MARGIN = 24;

export interface TransformLayoutPoint {
  x: number;
  y: number;
}

export interface TransformNodeLayout {
  node: DependencyGraphNode;
  /** Top-left corner, React Flow convention. */
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface TransformEdgeLayout {
  id: string;
  source: string;
  target: string;
  viaAssetKind: string;
  /** Interior waypoints of dagre's route: the label position and any
   * dummy nodes that carry a long edge across intermediate layers. The
   * endpoints are omitted; the renderer starts and ends at the handles. */
  waypoints: TransformLayoutPoint[];
  /** Centre of the edge label box. */
  labelX: number;
  labelY: number;
}

export interface TransformGraphLayout {
  nodes: TransformNodeLayout[];
  edges: TransformEdgeLayout[];
}

/** Height of a node's rendered box, including border and padding. */
export function transformNodeHeight(node: DependencyGraphNode): number {
  const metaRows =
    (node.schedule_cron ? 1 : 0) + (node.output_asset_id == null ? 1 : 0);
  return (
    2 * NODE_BORDER_PX +
    2 * NODE_PADDING_Y_PX +
    NODE_BADGE_ROW_PX +
    NODE_ROW_GAP_PX +
    NODE_NAME_LINE_PX * NODE_NAME_MAX_LINES +
    metaRows * (NODE_ROW_GAP_PX + NODE_META_ROW_PX)
  );
}

function transformEdgeId(edge: {
  from_transform_id: string;
  to_transform_id: string;
  via_asset_kind: string;
  via_asset_id: string;
}): string {
  return `${edge.from_transform_id}->${edge.to_transform_id}:${edge.via_asset_kind}:${edge.via_asset_id}`;
}

/** Layered left-to-right layout (dagre) of the transform dependency
 * graph. Nodes are sized from the same metrics the renderer uses, and
 * edge labels are laid out as boxes of their own, so neither nodes nor
 * labels overlap. Cycles are tolerated (dagre breaks them internally
 * and restores edge direction). Edges whose endpoints are not in the
 * node set are dropped because they cannot be drawn. */
export function layoutTransformDependencyGraph(
  graph: DependencyGraphResponse,
): TransformGraphLayout {
  const g = new graphlib.Graph({ multigraph: true });
  g.setGraph({
    rankdir: "LR",
    nodesep: NODE_SEP,
    edgesep: EDGE_SEP,
    ranksep: RANK_SEP,
    marginx: MARGIN,
    marginy: MARGIN,
  });

  // Insertion order seeds dagre's in-layer ordering; sort by name so
  // the layout is deterministic regardless of backend row order.
  const sortedNodes = [...graph.nodes].sort(
    (a, b) =>
      a.display_name.localeCompare(b.display_name) || a.id.localeCompare(b.id),
  );
  const byId = new Map<string, DependencyGraphNode>();
  for (const node of sortedNodes) {
    if (byId.has(node.id)) continue;
    byId.set(node.id, node);
    g.setNode(node.id, {
      width: NODE_WIDTH,
      height: transformNodeHeight(node),
    });
  }

  const drawable: {
    id: string;
    source: string;
    target: string;
    viaAssetKind: string;
  }[] = [];
  const seenEdgeIds = new Set<string>();
  for (const edge of graph.edges) {
    if (!byId.has(edge.from_transform_id) || !byId.has(edge.to_transform_id)) {
      continue;
    }
    const id = transformEdgeId(edge);
    if (seenEdgeIds.has(id)) continue;
    seenEdgeIds.add(id);
    drawable.push({
      id,
      source: edge.from_transform_id,
      target: edge.to_transform_id,
      viaAssetKind: edge.via_asset_kind,
    });
    g.setEdge(
      edge.from_transform_id,
      edge.to_transform_id,
      {
        width: EDGE_LABEL_WIDTH,
        height: EDGE_LABEL_HEIGHT,
        labelpos: "c",
      },
      id,
    );
  }

  layout(g);

  const nodes: TransformNodeLayout[] = [];
  for (const node of byId.values()) {
    const placed = g.node(node.id);
    nodes.push({
      node,
      x: placed.x - placed.width / 2,
      y: placed.y - placed.height / 2,
      width: placed.width,
      height: placed.height,
    });
  }

  const edges: TransformEdgeLayout[] = drawable.map((edge) => {
    const placed: PlacedEdgeLabel = g.edge({
      v: edge.source,
      w: edge.target,
      name: edge.id,
    });
    return {
      ...edge,
      waypoints: placed.points.slice(1, -1),
      labelX: placed.x,
      labelY: placed.y,
    };
  });

  return { nodes, edges };
}

/** Fields dagre writes onto an edge label during ``layout``. ``x``/``y``
 * are always set because every edge is given a label box. */
interface PlacedEdgeLabel {
  points: TransformLayoutPoint[];
  x: number;
  y: number;
}

/** SVG path through ``points``. Consecutive points are joined by cubic
 * segments whose control points are horizontal at both ends, so the
 * curve leaves and enters every waypoint horizontally (smooth for a
 * left-to-right layout) and passes exactly through the label point. */
export function smoothEdgePath(points: TransformLayoutPoint[]): string {
  if (points.length === 0) return "";
  const [first, ...rest] = points;
  let d = `M ${first.x},${first.y}`;
  let prev = first;
  for (const p of rest) {
    const midX = (prev.x + p.x) / 2;
    d += ` C ${midX},${prev.y} ${midX},${p.y} ${p.x},${p.y}`;
    prev = p;
  }
  return d;
}
