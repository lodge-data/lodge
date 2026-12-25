import type { EntityType } from "@/modules/admin/entityTypes/types";
import { actionNodeId, objectNodeId } from "./operationsGraphModel";
import type {
  ActionNode,
  ObjectNode,
  OperationalModel,
  StatePill,
  WorldNode,
} from "./types";
import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

/** The two jobs the workspace serves: work the objects, or author the model. */
export type OperationsMode = "operate" | "build";

/** Sub-views within Build. Operate is a single screen and has no sub-view. */
export type OperationsView =
  | "model"
  | "map"
  | "actions"
  | "rules"
  | "validation";

export interface ActionStateGroup {
  id: string;
  label: LocalizedText;
  state: StatePill | null;
  actions: ActionNode[];
}

export interface ObjectWorkbenchModel {
  object: ObjectNode;
  entityType: EntityType | null;
  actions: ActionNode[];
  stateGroups: ActionStateGroup[];
  issueCount: number;
  effectCount: number;
  worldTargets: WorldNode[];
  targets: Map<string, ObjectNode | WorldNode>;
}

export interface OperationsValidationIssue {
  id: string;
  severity: "error" | "warning";
  title: LocalizedText;
  detail: LocalizedText;
  nodeId: string | null;
  objectName: string | null;
  actionName: string | null;
}

export interface OperationsWorkbenchModel {
  objects: ObjectWorkbenchModel[];
  actions: ActionNode[];
  issues: OperationsValidationIssue[];
  targets: Map<string, ObjectNode | WorldNode>;
}

export type OperationsTargetType = Pick<
  ObjectNode | WorldNode,
  "name" | "display_name" | "states"
> | null;

export function buildOperationsWorkbench(
  model: OperationalModel,
  entityTypes: EntityType[],
): OperationsWorkbenchModel {
  const entityByName = new Map(entityTypes.map((type) => [type.name, type]));
  const objectByName = new Map(
    model.objects.map((object) => [object.name, object]),
  );
  const worldByName = new Map(
    model.world_types.map((world) => [world.name, world]),
  );
  const targets = new Map<string, ObjectNode | WorldNode>([
    ...model.world_types.map((world) => [world.name, world] as const),
    ...model.objects.map((object) => [object.name, object] as const),
  ]);
  const issues = validateOperationsModel(model, objectByName, worldByName);
  const issuesByObject = new Map<string, number>();
  for (const issue of issues) {
    if (issue.objectName) {
      issuesByObject.set(
        issue.objectName,
        (issuesByObject.get(issue.objectName) ?? 0) + 1,
      );
    }
  }

  const objects = model.objects.map((object) => {
    const actions = model.actions
      .filter((action) => action.target_entity_type === object.name)
      .sort(compareDisplay);
    return {
      object,
      entityType: entityByName.get(object.name) ?? null,
      actions,
      stateGroups: groupActionsByState(object, actions),
      issueCount: issuesByObject.get(object.name) ?? 0,
      effectCount: actions.reduce(
        (count, action) => count + action.effects.length,
        0,
      ),
      worldTargets: collectWorldTargets(actions, worldByName),
      targets,
    } satisfies ObjectWorkbenchModel;
  });

  return {
    objects: objects.sort((left, right) =>
      compareDisplay(left.object, right.object),
    ),
    actions: [...model.actions].sort(compareDisplay),
    issues,
    targets,
  };
}

export function nodeIdForIssue(
  issue: OperationsValidationIssue,
): string | null {
  if (issue.nodeId) return issue.nodeId;
  if (issue.actionName) return actionNodeId(issue.actionName);
  if (issue.objectName) return objectNodeId(issue.objectName);
  return null;
}

export function actionTransitionText(
  action: ActionNode,
  target: OperationsTargetType,
): string {
  const sourceStates = statePillsForNames(target, action.allowed_source_states);
  const resultState = action.resulting_state
    ? statePillForName(target, action.resulting_state)
    : null;
  if (resultState) {
    return sourceStates.length
      ? defineSourceText("Moves {value0} to {value1}", { value0: formatStateList(sourceStates), value1: resultState.display_name })
      : defineSourceText("Moves from any state to {value0}", { value0: resultState.display_name });
  }
  if (sourceStates.length) {
    return defineSourceText("Runs in {value0} without changing state", { value0: formatStateList(sourceStates) });
  }
  return defineSourceText("Runs without changing state");
}

export function statePillForName(
  target: OperationsTargetType,
  stateName: string,
): StatePill {
  const match = target?.states.find((state) => state.name === stateName);
  return (
    match ?? {
      name: stateName,
      display_name: humanizeStateName(stateName),
      color: null,
      terminal: false,
    }
  );
}

export function statePillsForNames(
  target: OperationsTargetType,
  stateNames: string[],
): StatePill[] {
  return stateNames.map((stateName) => statePillForName(target, stateName));
}

export function actionEffectText(
  action: ActionNode,
  targetTypes?: Map<string, ObjectNode | WorldNode>,
): string {
  if (action.effects.length === 0) return defineSourceText("No external changes");
  const labels = new Set<string>();
  for (const effect of action.effects) {
    const name = effect.target.entity_type ?? effect.ref;
    if (name) labels.add(targetDisplayName(name, targetTypes));
  }
  if (labels.size === 0)
    return defineSourceText(
      "{count, plural, one {# change} other {# changes}}",
      { count: action.effects.length },
    );
  return Array.from(labels).slice(0, 3).join(", ");
}

export function actionAutomationText(action: ActionNode): string {
  if (action.execution_adapter === "email") return defineSourceText("Sends email");
  if (action.execution_adapter === "notification") return defineSourceText("Sends notification");
  if (action.execution_adapter === "webhook") return defineSourceText("Calls webhook");
  return defineSourceText("Manual action");
}

export function targetDisplayName(
  name: string,
  targets?: Map<string, ObjectNode | WorldNode>,
): string {
  return targets?.get(name)?.display_name ?? humanizeStateName(name);
}

export function actionSearchText(
  action: ActionNode,
  objectLabel: string | null,
): string {
  return [
    action.name,
    action.display_name,
    action.description ?? "",
    action.target_entity_type,
    objectLabel ?? "",
    action.side_effect_kind,
    action.execution_adapter,
    action.status,
  ]
    .join(" ")
    .toLowerCase();
}

function groupActionsByState(
  object: ObjectNode,
  actions: ActionNode[],
): ActionStateGroup[] {
  const groups: ActionStateGroup[] = [];
  const anyStateActions = actions.filter(
    (action) => action.allowed_source_states.length === 0,
  );
  if (anyStateActions.length > 0) {
    groups.push({
      id: "any",
      label: defineSourceText("Any state"),
      state: null,
      actions: anyStateActions,
    });
  }
  for (const state of object.states) {
    groups.push({
      id: state.name,
      label: state.display_name,
      state,
      actions: actions.filter((action) =>
        action.allowed_source_states.includes(state.name),
      ),
    });
  }
  return groups.length > 0
    ? groups
    : [
        {
          id: "none",
          label: defineSourceText("No states"),
          state: null,
          actions,
        },
      ];
}

function collectWorldTargets(
  actions: ActionNode[],
  worldByName: Map<string, WorldNode>,
): WorldNode[] {
  const names = new Set<string>();
  for (const action of actions) {
    for (const effect of action.effects) {
      const typeName = effect.target.entity_type;
      if (typeName && worldByName.has(typeName)) names.add(typeName);
    }
  }
  return Array.from(names)
    .map((name) => worldByName.get(name))
    .filter((world): world is WorldNode => world !== undefined)
    .sort(compareDisplay);
}

function validateOperationsModel(
  model: OperationalModel,
  objectByName: Map<string, ObjectNode>,
  worldByName: Map<string, WorldNode>,
): OperationsValidationIssue[] {
  const issues: OperationsValidationIssue[] = [];
  for (const object of model.objects) {
    if (object.states.length === 0) {
      issues.push({
        id: `object:${object.name}:no-states`,
        severity: "warning",
        title: defineSourceText("{value0} has no states", {
          value0: object.display_name,
        }),
        detail: defineSourceText(
          "Operators need at least one state to understand the object's lifecycle.",
        ),
        nodeId: objectNodeId(object.name),
        objectName: object.name,
        actionName: null,
      });
    }
  }
  const worldNames = new Set(model.world_types.map((world) => world.name));
  for (const action of model.actions) {
    const object = objectByName.get(action.target_entity_type);
    // A world target has no states, so there is nothing more to check.
    if (!object && worldNames.has(action.target_entity_type)) continue;
    if (!object) {
      issues.push({
        id: `action:${action.name}:missing-target`,
        severity: "error",
        title: defineSourceText("{value0} runs on an unknown object type", {
          value0: action.display_name,
        }),
        detail: defineSourceText(
          'Target type "{value0}" is not an object type in this model.',
          { value0: action.target_entity_type },
        ),
        nodeId: actionNodeId(action.name),
        objectName: null,
        actionName: action.name,
      });
      continue;
    }
    const stateNames = new Set(object.states.map((state) => state.name));
    for (const state of action.allowed_source_states) {
      if (!stateNames.has(state)) {
        issues.push({
          id: `action:${action.name}:allowed:${state}`,
          severity: "error",
          title: defineSourceText(
            "{value0} references an unknown source state",
            {
              value0: action.display_name,
            },
          ),
          detail: defineSourceText('"{value0}" is not a state on {value1}.', {
            value0: state,
            value1: object.display_name,
          }),
          nodeId: actionNodeId(action.name),
          objectName: object.name,
          actionName: action.name,
        });
      }
    }
    if (action.resulting_state && !stateNames.has(action.resulting_state)) {
      issues.push({
        id: `action:${action.name}:result:${action.resulting_state}`,
        severity: "error",
        title: defineSourceText("{value0} writes an unknown result state", {
          value0: action.display_name,
        }),
        detail: defineSourceText('"{value0}" is not a state on {value1}.', {
          value0: action.resulting_state,
          value1: object.display_name,
        }),
        nodeId: actionNodeId(action.name),
        objectName: object.name,
        actionName: action.name,
      });
    }
    for (const effect of action.effects) {
      const targetType = effect.target.entity_type;
      if (
        targetType &&
        !objectByName.has(targetType) &&
        !worldByName.has(targetType)
      ) {
        issues.push({
          id: `action:${action.name}:effect:${effect.ref}`,
          severity: "warning",
          title: defineSourceText("{value0} affects an unknown type", {
            value0: action.display_name,
          }),
          detail: defineSourceText(
            'Effect target "{value0}" is not in the current operational or world reference graph.',
            { value0: targetType },
          ),
          nodeId: actionNodeId(action.name),
          objectName: object.name,
          actionName: action.name,
        });
      }
    }
  }
  return issues;
}

function compareDisplay<T extends { display_name: string }>(left: T, right: T) {
  return left.display_name.localeCompare(right.display_name);
}

function formatStateList(states: StatePill[]): string {
  const labels = states.map((state) => state.display_name);
  if (labels.length <= 1) return labels[0] ?? "";
  if (labels.length === 2) return `${labels[0]} or ${labels[1]}`;
  return `${labels.slice(0, -1).join(", ")}, or ${labels[labels.length - 1]}`;
}

function humanizeStateName(value: string): string {
  return (
    value
      .split("_")
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ") || value
  );
}
