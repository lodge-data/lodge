import { graphlib, layout } from "@dagrejs/dagre";
import { MarkerType, Position, type Edge, type Node } from "@xyflow/react";

import { isOpenRun } from "@/modules/approvals/api";

import type {
  ActionNode,
  OperationalModel,
  RuntimeObject,
  StatePill,
} from "./types";

export type LifecycleGraphFocus =
  { kind: "state"; name: string } | { kind: "action"; name: string };

export interface LifecycleGraphNodeData extends Record<string, unknown> {
  kind: LifecycleGraphFocus["kind"];
  name: string;
  label: string;
  detail: string;
  color: string | null;
  terminal: boolean;
  activity: { status: string; count: number }[];
  selected: boolean;
  onSelect: (focus: LifecycleGraphFocus) => void;
}

export type LifecycleGraphNode = Node<LifecycleGraphNodeData, "lifecycle">;

const STATE_WIDTH = 190;
const ACTION_WIDTH = 210;
const NODE_HEIGHT = 68;

export function buildLifecycleGraph(
  model: OperationalModel | null,
  entityType: string | null,
  objects: RuntimeObject[],
  focus: LifecycleGraphFocus | null,
  onSelect: (focus: LifecycleGraphFocus) => void,
): { nodes: LifecycleGraphNode[]; edges: Edge[] } {
  const objectType = model?.objects.find(
    (object) => object.name === entityType,
  );
  if (!objectType) return { nodes: [], edges: [] };
  const actions = (model?.actions ?? []).filter(
    (action) =>
      action.target_entity_type === entityType &&
      action.status === "active" &&
      Boolean(action.resulting_state),
  );
  const liveByAction = liveOperationCounts(objects);
  const nodes: LifecycleGraphNode[] = [
    ...objectType.states.map((state) => stateNode(state, focus, onSelect)),
    ...actions.map((action) =>
      actionNode(action, liveByAction, focus, onSelect),
    ),
  ];
  const nodeIds = new Set(nodes.map((node) => node.id));
  const edges = actionEdges(actions, objectType.states).filter(
    (edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target),
  );
  positionWithDagre(nodes, edges);
  return { nodes, edges };
}

function stateNode(
  state: StatePill,
  focus: LifecycleGraphFocus | null,
  onSelect: (focus: LifecycleGraphFocus) => void,
): LifecycleGraphNode {
  const nodeFocus = { kind: "state", name: state.name } as const;
  return {
    id: stateId(state.name),
    type: "lifecycle",
    position: { x: 0, y: 0 },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    data: {
      ...nodeFocus,
      label: state.display_name,
      detail: state.terminal ? "Terminal state" : "Lifecycle state",
      color: state.color ?? null,
      terminal: state.terminal,
      activity: [],
      selected: focus?.kind === "state" && focus.name === state.name,
      onSelect,
    },
  };
}

function actionNode(
  action: ActionNode,
  liveByAction: Map<string, Map<string, number>>,
  focus: LifecycleGraphFocus | null,
  onSelect: (focus: LifecycleGraphFocus) => void,
): LifecycleGraphNode {
  const nodeFocus = { kind: "action", name: action.name } as const;
  return {
    id: actionId(action.name),
    type: "lifecycle",
    position: { x: 0, y: 0 },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    data: {
      ...nodeFocus,
      label: action.display_name,
      detail: "Moves object state",
      color: null,
      terminal: false,
      activity: [...(liveByAction.get(action.name) ?? [])].map(
        ([status, count]) => ({ status, count }),
      ),
      selected: focus?.kind === "action" && focus.name === action.name,
      onSelect,
    },
  };
}

function actionEdges(actions: ActionNode[], states: StatePill[]): Edge[] {
  const edges: Edge[] = [];
  for (const action of actions) {
    const sources = action.allowed_source_states.length
      ? action.allowed_source_states
      : states.map((state) => state.name);
    for (const source of sources) {
      edges.push(
        edge(
          `${source}:${action.name}:in`,
          stateId(source),
          actionId(action.name),
        ),
      );
    }
    if (action.resulting_state) {
      edges.push(
        edge(
          `${action.name}:${action.resulting_state}:out`,
          actionId(action.name),
          stateId(action.resulting_state),
        ),
      );
    }
  }
  return edges;
}

function edge(id: string, source: string, target: string): Edge {
  return {
    id,
    source,
    target,
    type: "smoothstep",
    markerEnd: { type: MarkerType.ArrowClosed },
    style: { stroke: "var(--muted-foreground)", strokeWidth: 1.2 },
  };
}

function positionWithDagre(nodes: LifecycleGraphNode[], edges: Edge[]) {
  const graph = new graphlib.Graph().setDefaultEdgeLabel(() => ({}));
  graph.setGraph({
    rankdir: "LR",
    ranksep: 70,
    nodesep: 34,
    marginx: 20,
    marginy: 20,
  });
  for (const node of nodes) {
    graph.setNode(node.id, {
      width: node.data.kind === "action" ? ACTION_WIDTH : STATE_WIDTH,
      height: NODE_HEIGHT,
    });
  }
  for (const item of edges) graph.setEdge(item.source, item.target);
  layout(graph);
  for (const node of nodes) {
    const point = graph.node(node.id) as { x: number; y: number };
    const width = node.data.kind === "action" ? ACTION_WIDTH : STATE_WIDTH;
    node.position = { x: point.x - width / 2, y: point.y - NODE_HEIGHT / 2 };
  }
}

function liveOperationCounts(
  objects: RuntimeObject[],
): Map<string, Map<string, number>> {
  const counts = new Map<string, Map<string, number>>();
  for (const object of objects) {
    const operation = object.latest_operation;
    if (!operation?.operation_name || !isOpenRun(operation.status)) continue;
    const statuses =
      counts.get(operation.operation_name) ?? new Map<string, number>();
    statuses.set(operation.status, (statuses.get(operation.status) ?? 0) + 1);
    counts.set(operation.operation_name, statuses);
  }
  return counts;
}

function stateId(name: string) {
  return `state:${name}`;
}

function actionId(name: string) {
  return `action:${name}`;
}
