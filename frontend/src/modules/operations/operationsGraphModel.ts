import { MarkerType, Position, type Edge, type Node } from "@xyflow/react";
import type {
  ActionNode,
  ModelEdge,
  ObjectNode,
  OperationalModel,
  WorldNode,
} from "./types";
import { defineText, sourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type OperationsGraphNodeKind = "object" | "action" | "world";

export interface OperationsGraphNodeData extends Record<string, unknown> {
  kind: OperationsGraphNodeKind;
  name: string;
  displayName: string;
  detail: LocalizedText;
  selected: boolean;
  object?: ObjectNode;
  action?: ActionNode;
  targetType?: ObjectNode | WorldNode;
  world?: WorldNode;
  onSelect: (nodeId: string) => void;
}

export type OperationsGraphNode = Node<OperationsGraphNodeData, "operations">;

export type OperationsGraphFocus =
  | { kind: "object"; name: string }
  | { kind: "action"; name: string }
  | { kind: "world"; name: string };

const NODE_HEIGHT = 188;
const COLUMN_GAP = 430;
const ROW_GAP = 52;

export function objectNodeId(name: string) {
  return `object:${name}`;
}

export function actionNodeId(name: string) {
  return `action:${name}`;
}

export function worldNodeId(name: string) {
  return `world:${name}`;
}

export function buildOperationsGraph(
  model: OperationalModel,
  selectedNodeId: string | null,
  onSelect: (nodeId: string) => void,
  translate: (text: LocalizedText) => string = sourceText,
): { nodes: OperationsGraphNode[]; edges: Edge[] } {
  const objects = [...model.objects].sort(compareDisplay);
  const actions = [...model.actions].sort(compareDisplay);
  const worlds = [...model.world_types].sort(compareDisplay);
  const targetByName = targetTypeMap(objects, worlds);
  const nodes: OperationsGraphNode[] = [
    ...objects.map((object, index) =>
      makeNode({
        id: objectNodeId(object.name),
        kind: "object",
        displayName: object.display_name,
        detail: defineText("{value0} state{value1}", {
          value0: object.states.length,
          value1: object.states.length === 1 ? "" : "s",
        }),
        object,
        selectedNodeId,
        onSelect,
        column: 0,
        index,
        count: objects.length,
      }),
    ),
    ...actions.map((action, index) =>
      makeNode({
        id: actionNodeId(action.name),
        kind: "action",
        displayName: action.display_name,
        detail: targetDetail(action, targetByName),
        action,
        targetType: targetByName.get(action.target_entity_type),
        selectedNodeId,
        onSelect,
        column: 1,
        index,
        count: actions.length,
      }),
    ),
    ...worlds.map((world, index) =>
      makeNode({
        id: worldNodeId(world.name),
        kind: "world",
        displayName: world.display_name,
        detail: world.stratum,
        world,
        selectedNodeId,
        onSelect,
        column: 2,
        index,
        count: worlds.length,
      }),
    ),
  ];
  const nodeIds = new Set(nodes.map((node) => node.id));

  return {
    nodes,
    edges: model.edges
      .filter((edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target))
      .map((edge) => makeEdge(edge, selectedNodeId, translate)),
  };
}

export function buildFocusedOperationsGraph(
  model: OperationalModel,
  focus: OperationsGraphFocus | null,
  selectedNodeId: string | null,
  onSelect: (nodeId: string) => void,
  translate: (text: LocalizedText) => string = sourceText,
): { nodes: OperationsGraphNode[]; edges: Edge[] } {
  if (!focus) return { nodes: [], edges: [] };

  const objectNames = new Set<string>();
  const actionNames = new Set<string>();
  const worldNames = new Set<string>();
  const actionsByName = new Map(
    model.actions.map((action) => [action.name, action]),
  );
  const targetByName = targetTypeMap(model.objects, model.world_types);

  const addEndpoint = (nodeId: string) => {
    const parsed = parseNodeId(nodeId);
    if (!parsed) return;
    if (parsed.kind === "object") objectNames.add(parsed.name);
    if (parsed.kind === "action") actionNames.add(parsed.name);
    if (parsed.kind === "world") worldNames.add(parsed.name);
  };
  const addActionNeighborhood = (actionName: string) => {
    const action = actionsByName.get(actionName);
    if (!action) return;
    actionNames.add(action.name);
    const target = targetByName.get(action.target_entity_type);
    if (target && "enabled" in target) objectNames.add(target.name);
    else if (target) worldNames.add(target.name);
    for (const edge of model.edges) {
      if (
        edge.source === actionNodeId(action.name) ||
        edge.target === actionNodeId(action.name)
      ) {
        addEndpoint(edge.source);
        addEndpoint(edge.target);
      }
    }
  };

  if (focus.kind === "object") {
    objectNames.add(focus.name);
    for (const action of model.actions) {
      if (action.target_entity_type === focus.name)
        addActionNeighborhood(action.name);
    }
  } else if (focus.kind === "action") {
    addActionNeighborhood(focus.name);
  } else {
    worldNames.add(focus.name);
    for (const edge of model.edges) {
      if (
        edge.source === worldNodeId(focus.name) ||
        edge.target === worldNodeId(focus.name)
      ) {
        addEndpoint(edge.source);
        addEndpoint(edge.target);
      }
    }
    for (const actionName of Array.from(actionNames))
      addActionNeighborhood(actionName);
  }

  const objects = model.objects
    .filter((object) => objectNames.has(object.name))
    .sort(compareDisplay);
  const actions = model.actions
    .filter((action) => actionNames.has(action.name))
    .sort(compareDisplay);
  const worlds = model.world_types
    .filter((world) => worldNames.has(world.name))
    .sort(compareDisplay);
  const nodes: OperationsGraphNode[] = [
    ...objects.map((object, index) =>
      makeNode({
        id: objectNodeId(object.name),
        kind: "object",
        displayName: object.display_name,
        detail: defineText("{value0} state{value1}", {
          value0: object.states.length,
          value1: object.states.length === 1 ? "" : "s",
        }),
        object,
        selectedNodeId,
        onSelect,
        column: 0,
        index,
        count: objects.length,
      }),
    ),
    ...actions.map((action, index) =>
      makeNode({
        id: actionNodeId(action.name),
        kind: "action",
        displayName: action.display_name,
        detail: targetDetail(action, targetByName),
        action,
        targetType: targetByName.get(action.target_entity_type),
        selectedNodeId,
        onSelect,
        column: 1,
        index,
        count: actions.length,
      }),
    ),
    ...worlds.map((world, index) =>
      makeNode({
        id: worldNodeId(world.name),
        kind: "world",
        displayName: world.display_name,
        detail: world.stratum,
        world,
        selectedNodeId,
        onSelect,
        column: 2,
        index,
        count: worlds.length,
      }),
    ),
  ];
  const nodeIds = new Set(nodes.map((node) => node.id));
  return {
    nodes,
    edges: model.edges
      .filter((edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target))
      .map((edge) => makeEdge(edge, selectedNodeId, translate)),
  };
}

function makeNode({
  id,
  kind,
  displayName,
  detail,
  object,
  action,
  targetType,
  world,
  selectedNodeId,
  onSelect,
  column,
  index,
  count,
}: {
  id: string;
  kind: OperationsGraphNodeKind;
  displayName: string;
  detail: LocalizedText;
  object?: ObjectNode;
  action?: ActionNode;
  targetType?: ObjectNode | WorldNode;
  world?: WorldNode;
  selectedNodeId: string | null;
  onSelect: (nodeId: string) => void;
  column: number;
  index: number;
  count: number;
}): OperationsGraphNode {
  const totalHeight = Math.max(0, count - 1) * (NODE_HEIGHT + ROW_GAP);
  return {
    id,
    type: "operations",
    position: {
      x: column * COLUMN_GAP,
      y: index * (NODE_HEIGHT + ROW_GAP) - totalHeight / 2,
    },
    sourcePosition: kind === "world" ? Position.Left : Position.Right,
    targetPosition: kind === "object" ? Position.Right : Position.Left,
    data: {
      kind,
      name: object?.name ?? action?.name ?? world?.name ?? id,
      displayName,
      detail,
      object,
      action,
      targetType,
      world,
      selected: selectedNodeId === id,
      onSelect,
    },
    draggable: false,
    selectable: true,
  };
}

function makeEdge(
  edge: ModelEdge,
  selectedNodeId: string | null,
  translate: (text: LocalizedText) => string,
): Edge {
  const toObject = edge.target.startsWith("object:");
  const selected =
    edge.source === selectedNodeId || edge.target === selectedNodeId;
  const slot = edgeHandleSlot(edge.id);
  return {
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: "bezier",
    sourceHandle: toObject ? `left-${slot}` : `right-${slot}`,
    targetHandle: toObject ? `right-${slot}` : `left-${slot}`,
    label:
      edge.kind === "operates_on"
        ? undefined
        : edge.label || translate(defineText("affects")),
    markerEnd: { type: MarkerType.ArrowClosed },
    interactionWidth: 18,
    style: {
      stroke: selected
        ? "var(--primary)"
        : edge.kind === "operates_on"
          ? "var(--foreground)"
          : "var(--muted-foreground)",
      strokeWidth: selected ? 2.2 : 1.4,
      strokeDasharray: edge.kind === "mutates" ? "6 5" : undefined,
    },
    labelBgStyle: {
      fill: "var(--background)",
      fillOpacity: 0.9,
    },
    labelBgPadding: [5, 3],
    labelBgBorderRadius: 5,
    labelStyle: {
      fill: "var(--muted-foreground)",
      fontSize: 11,
    },
  };
}

function edgeHandleSlot(value: string): "top" | "middle" | "bottom" {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = (hash + value.charCodeAt(index)) % 3;
  }
  return hash === 0 ? "top" : hash === 1 ? "middle" : "bottom";
}

function compareDisplay<T extends { display_name: string }>(left: T, right: T) {
  return left.display_name.localeCompare(right.display_name);
}

function targetTypeMap(objects: ObjectNode[], worlds: WorldNode[]) {
  return new Map<string, ObjectNode | WorldNode>([
    ...worlds.map((world) => [world.name, world] as const),
    ...objects.map((object) => [object.name, object] as const),
  ]);
}

function targetDetail(
  action: ActionNode,
  targetByName: Map<string, ObjectNode | WorldNode>,
) {
  const target = targetByName.get(action.target_entity_type);
  return target
    ? `Runs on ${target.display_name}`
    : `Runs on ${action.target_entity_type}`;
}

function parseNodeId(nodeId: string): OperationsGraphFocus | null {
  const separator = nodeId.indexOf(":");
  if (separator <= 0) return null;
  const kind = nodeId.slice(0, separator);
  const name = nodeId.slice(separator + 1);
  if (kind === "object" || kind === "action" || kind === "world")
    return { kind, name };
  return null;
}
