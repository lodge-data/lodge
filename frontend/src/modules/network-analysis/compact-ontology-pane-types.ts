import type { usePickMode } from "@/modules/lineage/usePickMode";

export type PickMode = ReturnType<typeof usePickMode>;

export interface ContextMenuState {
  x: number;
  y: number;
  nodeId: string;
  nodeLabel: string;
  nodeType: string;
}

/** The node-summary card a left click opens, anchored at the click point
 *  in viewport (client) coordinates. */
export interface NodeSummaryState {
  x: number;
  y: number;
  nodeId: string;
  /** What the clicked mark itself asserts, one worded line each, shown
   *  under the entity's name. A place on the all-time map says when the
   *  entity was there. */
  contextRows?: string[];
}

export type FocusTunnelMode = "off" | "one-hop" | "path";

export interface GraphUiSnapshot {
  hiddenNodeIds: string[];
  selectedNodeId: string | null;
  focusTunnelMode: FocusTunnelMode;
  pathOnly: boolean;
  highlightedPath: string[];
  highlightedNodeIds: string[];
  nodePositions?: Array<{ nodeId: string; position: [number, number] }>;
}

export type GraphNodePositionSnapshot = NonNullable<
  GraphUiSnapshot["nodePositions"]
>;
