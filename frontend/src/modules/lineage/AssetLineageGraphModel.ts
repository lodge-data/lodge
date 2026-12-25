import { graphlib, layout } from "@dagrejs/dagre";
import type { CSSProperties } from "react";
import { MarkerType, type Edge, type Node } from "@xyflow/react";
import type { AssetKind } from "@/modules/workspace/api";
import { defineSourceText } from "@/lib/i18n";
import { formatAssetLabel } from "@/modules/workspace/format";
import type { LineageEdge, LineageNode, LineageResponse } from "./api";
import { groupPipelineSteps } from "./lineagePipelineGroups";
import { getOriginNode } from "./lineageOrigin";
import { foldCopies, foldOffPath, lineageNodeKey, visibleLineageEdges } from "./lineageFolding";

export { lineageNodeKey };
export { lineageKindOptions } from "./lineageOrigin";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export const NODE_WIDTH = 260;
const NODE_HEIGHT = 56;
const NODESEP = 24;
const MIN_RANKSEP = 72;
// An expanded pipeline is a box around its steps with a one-line header above
// them. The header sits in the gap dagre leaves above the cluster, so the gap
// between nodes in a rank widens to fit it whenever a pipeline is expanded.
export const PIPELINE_HEADER_HEIGHT = 30;
const PIPELINE_PADDING = 12;

// Title wrapping: the node shows its whole name, so the layout has to know how
// tall that makes it. Characters per line is deliberately conservative (the
// title is 13px semibold in about 200px), and each extra line is 13px * 1.3.
const TITLE_CHARS_PER_LINE = 26;
const TITLE_LINE_HEIGHT = 17;
const STEP_COUNT_LINE_HEIGHT = 16;

// Edge labels sit in the gap between ranks. The gap is widened to the widest
// label plus clearance, so a label never lands on a node. Width is an estimate
// of the 10px medium label plus its padding and border.
const EDGE_LABEL_CHAR_WIDTH = 6;
const EDGE_LABEL_CHROME = 16;
// The label is centred on the edge's midpoint, so it needs half its width of
// space on each side; 56px leaves about 28px between label and node.
const EDGE_LABEL_CLEARANCE = 56;

export type LineageRFNode = Node<LineageNodeData, "lineage" | "lineagePipelineGroup">;
export type LineageRFEdge = Edge<LineageEdgeData, "lineageEdge">;

export interface LineageNodeData extends Record<string, unknown> {
  kind: AssetKind;
  id: string;
  name: string | null;
  projectId: string | null;
  accessible: boolean;
  avatarUrl: string | null;
  isOrigin: boolean;
  isFocused: boolean;
  /** Set when the graph marks original sources and nothing shown feeds this node. */
  isOriginalSource?: boolean;
  onFocusNode?: (nodeKey: string) => void;
  /** Set on a pipeline that ran steps shown in this graph. */
  pipeline?: LineagePipelineData;
  /** Set on the first of an asset's copies; the rest fold into it. */
  copies?: LineageCopiesData;
  /** Set on a node standing for the inputs off the followed path, or on one
   *  such input the reader opened. */
  others?: LineageOthersData;
}

export interface LineageOthersData {
  /** The inputs that feed the path directly, as node keys. */
  memberKeys: readonly string[];
  /** Assets further upstream that reach the path only through them. */
  upstreamCount: number;
  collapsed: boolean;
  onToggle?: (nodeKey: string) => void;
}

export interface LineageCopiesData {
  /** Every copy, this one included, as node keys. */
  memberKeys: readonly string[];
  collapsed: boolean;
  onToggle?: (nodeKey: string) => void;
}

export interface LineagePipelineData {
  collapsed: boolean;
  /** The steps the pipeline ran, as node keys. */
  memberKeys: readonly string[];
  containsOrigin: boolean;
  /** The origin or the selected node is one of the pipeline's members. */
  containsSelection: boolean;
  onToggle?: (nodeKey: string) => void;
}

export interface LineageEdgeData extends Record<string, unknown> {
  edge: LineageEdge;
  label: LocalizedText;
  /** Animate the direction data moves along this edge. */
  flowing: boolean;
}

/** Past this many visible edges the flow is shown by arrowheads alone, so a
 *  large graph is not repainting hundreds of animated paths every frame. */
export const FLOW_ANIMATION_EDGE_LIMIT = 300;

interface LineageLayoutInput {
  originKind: AssetKind;
  originId: string;
  upstream: LineageResponse;
  downstream: LineageResponse;
  assetKindFilters: AssetKind[];
  collapsedPipelineKeys?: ReadonlySet<string>;
  /** Copies shown one by one; every other set of copies is one node. */
  expandedCopyKeys?: ReadonlySet<string>;
  /** Label each node nothing in the graph feeds as an original source. */
  markOriginalSources?: boolean;
  /** Assets on the path being followed. Every other input folds into one
   *  node per followed asset, and pipelines off the path start folded. */
  followedKeys?: ReadonlySet<string>;
  /** Folds of other inputs the reader opened, by representative key. */
  openedOtherKeys?: ReadonlySet<string>;
}

interface LineageSelection {
  focusedNodeKey?: string;
  selectedEdgeId?: string | null;
  onFocusNode?: (nodeKey: string) => void;
  onTogglePipeline?: (nodeKey: string) => void;
  onToggleCopies?: (nodeKey: string) => void;
  onToggleOthers?: (nodeKey: string) => void;
}

export interface LineageGraph {
  nodes: LineageRFNode[];
  edges: LineageRFEdge[];
}

export function buildLineageGraph(input: LineageLayoutInput & LineageSelection): LineageGraph {
  return decorateLineageGraph(layoutLineageGraph(input), input);
}

/**
 * Apply focus and selection to a laid-out graph. Kept apart from the layout so
 * a click restyles nodes without running dagre again.
 */
export function decorateLineageGraph(
  graph: LineageGraph,
  {
    focusedNodeKey,
    selectedEdgeId,
    onFocusNode,
    onTogglePipeline,
    onToggleCopies,
    onToggleOthers,
  }: LineageSelection,
): LineageGraph {
  return {
    nodes: graph.nodes.map((node) => {
      const pipeline = node.data.pipeline;
      return {
        ...node,
        data: {
          ...node.data,
          isFocused: node.id === focusedNodeKey,
          onFocusNode,
          pipeline: pipeline && {
            ...pipeline,
            containsSelection:
              pipeline.containsOrigin ||
              (focusedNodeKey !== undefined && pipeline.memberKeys.includes(focusedNodeKey)),
            onToggle: onTogglePipeline,
          },
          copies: node.data.copies && { ...node.data.copies, onToggle: onToggleCopies },
          others: node.data.others && { ...node.data.others, onToggle: onToggleOthers },
        },
      };
    }),
    edges: graph.edges.map((edge) =>
      edge.id === selectedEdgeId ? { ...edge, style: edgeStyle(edge.data!.edge, true) } : edge,
    ),
  };
}

export function layoutLineageGraph({
  originKind,
  originId,
  upstream,
  downstream,
  assetKindFilters,
  collapsedPipelineKeys = new Set(),
  expandedCopyKeys = new Set(),
  markOriginalSources = false,
  followedKeys,
  openedOtherKeys = new Set(),
}: LineageLayoutInput): LineageGraph {
  const byKey = new Map<string, LineageNodeData>();
  const originKey = lineageNodeKey(originKind, originId);
  const activeKindFilters = new Set(assetKindFilters);
  const originNode = getOriginNode(originKind, originId, upstream, downstream);
  const shouldIncludeNode = (node: LineageNode) =>
    node.kind === originKind && node.id === originId
      ? true
      : activeKindFilters.size === 0 || activeKindFilters.has(node.kind);

  const register = (node: LineageNode) => {
    if (!shouldIncludeNode(node)) return;
    const key = lineageNodeKey(node.kind, node.id);
    if (byKey.has(key)) return;
    byKey.set(key, {
      kind: node.kind,
      id: node.id,
      name: node.name,
      projectId: node.project_id,
      accessible: node.accessible,
      avatarUrl: node.avatar_url,
      isOrigin: key === originKey,
      isFocused: false,
    });
  };

  register(originNode);
  for (const node of [...upstream.nodes, ...downstream.nodes]) register(node);

  const edgeSet = new Set<string>();
  const allEdges: LineageEdge[] = [];
  for (const edge of [...upstream.edges, ...downstream.edges]) {
    if (edgeSet.has(edge.id)) continue;
    edgeSet.add(edge.id);
    allEdges.push(edge);
  }

  const { parentOf, membersOf } = groupPipelineSteps(
    new Set(byKey.keys()),
    allEdges,
    lineageNodeKey,
  );
  // While a path is followed, a pipeline off it starts folded; the reader's
  // toggles flip whichever state a pipeline starts in.
  const startsFolded = (pipeline: string) =>
    followedKeys !== undefined &&
    !followedKeys.has(pipeline) &&
    !membersOf.get(pipeline)!.some((member) => followedKeys.has(member));
  const isCollapsed = (pipeline: string | undefined) =>
    pipeline !== undefined &&
    membersOf.has(pipeline) &&
    startsFolded(pipeline) !== collapsedPipelineKeys.has(pipeline);
  for (const [pipeline, members] of membersOf) {
    byKey.get(pipeline)!.pipeline = {
      collapsed: isCollapsed(pipeline),
      memberKeys: members,
      containsOrigin: members.includes(originKey),
      containsSelection: false,
    };
  }
  const expandedGroups = new Set(
    [...membersOf.keys()].filter((pipeline) => !isCollapsed(pipeline)),
  );
  const drawnKey = (key: string) => {
    const pipeline = parentOf.get(key);
    return isCollapsed(pipeline) ? pipeline! : key;
  };
  // An open pipeline and its steps stay on the path, so its box keeps them.
  const foldOf = followedKeys
    ? foldOffPath(
        byKey,
        allEdges,
        drawnKey,
        new Set([originKey, ...expandedGroups].flatMap((key) => [key, ...(membersOf.get(key) ?? [])])),
        followedKeys,
        openedOtherKeys,
      )
    : new Map<string, string>();
  // Pipeline steps and folded inputs keep their own folding.
  const copyOf = foldCopies(
    byKey,
    allEdges,
    (key) =>
      byKey.get(key)!.isOrigin ||
      parentOf.has(key) ||
      membersOf.has(key) ||
      foldOf.has(key) ||
      byKey.get(key)!.others !== undefined,
    expandedCopyKeys,
  );
  const visibleKey = (key: string) => {
    const drawn = drawnKey(key);
    return foldOf.get(drawn) ?? (drawn === key ? (copyOf.get(key) ?? key) : drawn);
  };
  const visibleEdges = visibleLineageEdges(allEdges, byKey, parentOf, visibleKey);

  const g = new graphlib.Graph({ multigraph: true, compound: true });
  g.setGraph({
    rankdir: "LR",
    nodesep: expandedGroups.size > 0 ? NODESEP + PIPELINE_HEADER_HEIGHT : NODESEP,
    ranksep: rankSeparation(visibleEdges.map(({ edge }) => edge)),
    marginx: 24,
    marginy: 24 + (expandedGroups.size > 0 ? PIPELINE_HEADER_HEIGHT : 0),
  });
  g.setDefaultEdgeLabel(() => ({}));
  for (const [key, data] of byKey) {
    if (visibleKey(key) !== key) continue;
    if (expandedGroups.has(key)) {
      g.setNode(key, {});
      continue;
    }
    g.setNode(key, { width: NODE_WIDTH, height: lineageNodeHeight(data) });
  }
  for (const [member, pipeline] of parentOf) {
    if (expandedGroups.has(pipeline)) g.setParent(member, pipeline);
  }
  // dagre cannot route an edge to a cluster, so an edge on an expanded
  // pipeline itself is laid out from one of its members instead.
  const layoutKey = (key: string) =>
    expandedGroups.has(key) ? membersOf.get(key)![0]! : key;
  for (const edge of visibleEdges) {
    const source = layoutKey(edge.source);
    const target = layoutKey(edge.target);
    if (source !== target) g.setEdge(source, target, {}, edge.edge.id);
  }
  layout(g);

  const groupBoxes = new Map<string, { x: number; y: number; width: number; height: number }>();
  for (const pipeline of expandedGroups) {
    const box = g.node(pipeline);
    if (!box) continue;
    groupBoxes.set(pipeline, {
      x: box.x - box.width / 2 - PIPELINE_PADDING,
      y: box.y - box.height / 2 - PIPELINE_HEADER_HEIGHT,
      width: box.width + PIPELINE_PADDING * 2,
      height: box.height + PIPELINE_HEADER_HEIGHT + PIPELINE_PADDING,
    });
  }

  // React Flow needs a parent ahead of its children.
  const nodes: LineageRFNode[] = [];
  for (const [pipeline, box] of groupBoxes) {
    nodes.push({
      id: pipeline,
      type: "lineagePipelineGroup",
      position: { x: box.x, y: box.y },
      data: byKey.get(pipeline)!,
      width: box.width,
      height: box.height,
      zIndex: -1,
    });
  }
  for (const [key, data] of byKey) {
    if (visibleKey(key) !== key || expandedGroups.has(key)) continue;
    const pos = g.node(key);
    if (!pos) continue;
    const parent = parentOf.get(key);
    const parentBox = parent ? groupBoxes.get(parent) : undefined;
    const x = pos.x - NODE_WIDTH / 2;
    const y = pos.y - pos.height / 2;
    nodes.push({
      id: key,
      type: "lineage",
      position: parentBox ? { x: x - parentBox.x, y: y - parentBox.y } : { x, y },
      ...(parentBox ? { parentId: parent, extent: "parent" as const } : {}),
      data,
      width: NODE_WIDTH,
      height: pos.height,
    });
  }

  const flowing = visibleEdges.length <= FLOW_ANIMATION_EDGE_LIMIT;
  const edges = visibleEdges.map(({ edge, source, target }) =>
    buildEdge(edge, source, target, flowing),
  );

  if (markOriginalSources) {
    // Where the data started: a node nothing shown here feeds.
    const fed = new Set(visibleEdges.map(({ target }) => target));
    for (const node of nodes) {
      if (node.type !== "lineage" || node.data.isOrigin || fed.has(node.id)) continue;
      node.data = { ...node.data, isOriginalSource: true };
    }
  }

  return { nodes, edges };
}

/** The name a lineage node shows; the layout sizes the node from the same text. */
export function lineageNodeLabel(data: LineageNodeData): string {
  if (!data.accessible) return defineSourceText("Restricted asset");
  return formatAssetLabel(data.name, data.kind, data.id);
}

/** Lines a title occupies when wrapped greedily at `maxChars` per line. */
export function wrappedLineCount(text: string, maxChars: number): number {
  let lines = 1;
  let used = 0;
  for (const word of text.split(/\s+/).filter(Boolean)) {
    if (used > 0 && used + 1 + word.length <= maxChars) {
      used += 1 + word.length;
      continue;
    }
    if (used > 0) lines += 1;
    // A word longer than a line is broken across lines.
    lines += Math.ceil(word.length / maxChars) - 1;
    used = word.length % maxChars || maxChars;
  }
  return lines;
}

function lineageNodeHeight(data: LineageNodeData): number {
  // A fold of other inputs shows a one-line count and what lies beyond it.
  if (data.others?.collapsed) return NODE_HEIGHT + STEP_COUNT_LINE_HEIGHT;
  const lines = wrappedLineCount(lineageNodeLabel(data), TITLE_CHARS_PER_LINE);
  // A collapsed pipeline or set of copies adds its count under the title.
  const subtitle = data.pipeline?.collapsed || data.copies ? STEP_COUNT_LINE_HEIGHT : 0;
  return NODE_HEIGHT + (lines - 1) * TITLE_LINE_HEIGHT + subtitle;
}

function edgeLabelParts(edge: LineageEdge): { type: string; count: string } {
  return {
    type: edge.edge_type.replace(/_/g, " "),
    count:
      edge.edge_count > 1
        ? ` (${edge.edge_count.toLocaleString(getActiveLocale())})`
        : "",
  };
}

function rankSeparation(edges: LineageEdge[]): number {
  const widestChars = Math.max(
    0,
    ...edges.map((edge) => {
      const { type, count } = edgeLabelParts(edge);
      return type.length + count.length;
    }),
  );
  return Math.max(
    MIN_RANKSEP,
    widestChars * EDGE_LABEL_CHAR_WIDTH + EDGE_LABEL_CHROME + EDGE_LABEL_CLEARANCE,
  );
}

function buildEdge(
  edge: LineageEdge,
  source: string,
  target: string,
  flowing: boolean,
): LineageRFEdge {
  const { type, count } = edgeLabelParts(edge);
  return {
    id: edge.id,
    type: "lineageEdge",
    source,
    target,
    data: {
      edge,
      label: defineText("{value0}{value1}", {
        value0: type,
        value1: count,
      }),
      flowing,
    },
    markerEnd: { type: MarkerType.ArrowClosed },
    style: edgeStyle(edge, false),
  };
}

function edgeStyle(edge: LineageEdge, selected: boolean): CSSProperties {
  return {
    stroke: selected
      ? "var(--foreground, #111827)"
      : edge.has_locator_provenance
        ? "var(--primary, #2563eb)"
        : "var(--border, #e5e7eb)",
    strokeWidth: selected ? 2.5 : edge.edge_count > 1 ? 1.5 : 1,
  };
}
