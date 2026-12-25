import { actionNodeId, objectNodeId, worldNodeId, type OperationsGraphFocus } from "./operationsGraphModel";
import type { ActionNode } from "./types";

export function slugify(value: string) {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

export function uniqueName(base: string, existing: Set<string>) {
  if (!existing.has(base)) return base;
  let index = 2;
  while (existing.has(`${base}_${index}`)) index += 1;
  return `${base}_${index}`;
}

export function selectedFromNodeId(nodeId: string | null) {
  if (!nodeId) return null;
  const separator = nodeId.indexOf(":");
  if (separator <= 0) return null;
  const kind = nodeId.slice(0, separator);
  const name = nodeId.slice(separator + 1);
  if (kind === "object" || kind === "action" || kind === "world") {
    return { kind, name } as const;
  }
  return null;
}

export function graphFocusFromSelection(objectName: string | null, action: ActionNode | null): OperationsGraphFocus | null {
  if (action) return { kind: "action", name: action.name };
  if (objectName) return { kind: "object", name: objectName };
  return null;
}

export function graphSelectedNodeIdFromFocus(focus: OperationsGraphFocus | null, action: ActionNode | null) {
  if (action) return actionNodeId(action.name);
  if (!focus) return null;
  if (focus.kind === "object") return objectNodeId(focus.name);
  if (focus.kind === "world") return worldNodeId(focus.name);
  return actionNodeId(focus.name);
}
