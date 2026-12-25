import type { EntityType } from "@/modules/admin/entityTypes/types";
import {
  formatDuration,
  propertyDisplayName,
  type OperationalRule,
  type OperationalRuleWrite,
} from "@/modules/operations/operationalRulesApi";
import type { ActionNode } from "@/modules/operations/types";
import { bindingSummary } from "./RuleBindingModel";

export function initialDraft(
  rule: OperationalRule | null,
  action: ActionNode | null,
  targetType: EntityType | null = null,
): OperationalRuleWrite {
  return rule
    ? {
        name: rule.name,
        description: rule.description,
        entity_type: rule.entity_type,
        trigger_kind: rule.trigger_kind,
        trigger_config: rule.trigger_config,
        condition: rule.condition,
        effect_kind: rule.effect_kind,
        operation_type_id: rule.operation_type_id,
        parameter_bindings: rule.parameter_bindings,
        severity: rule.severity ?? "warning",
      }
    : {
        name: "",
        description: null,
        entity_type: action?.target_entity_type ?? "",
        trigger_kind: defaultTriggerKind(targetType),
        trigger_config: {},
        condition: {},
        effect_kind: "propose_operation",
        operation_type_id: action?.id ?? "",
        parameter_bindings: {},
        severity: "warning",
      };
}

/** The trigger step's heading. Names the action this automation runs so the
 * step reads as "when should this run <action>", not just "when should it
 * wake" with no reminder of what it wakes -- that used to appear only on
 * the review step, three steps later. */
export function triggerStepHeading(action: ActionNode | null): string {
  return action
    ? `When should this run ${action.display_name}?`
    : "When should it wake?";
}

/** The review step's plain statement of what saving does to this
 * automation's armed state -- distinct for a brand-new automation (always
 * saved off) versus an existing one. Saving an existing rule never changes
 * ``enabled`` (the PUT rewrites only its definition), so an armed rule keeps
 * running and its next evaluation already uses the saved definition. */
export function reviewArmedStateMessage(rule: OperationalRule | null): string {
  if (!rule) {
    return "It will be saved off. Turn it on from the Automations workbench after inspection.";
  }
  return rule.enabled
    ? "This automation is armed. Saving applies these changes to the live automation immediately, and it stays armed."
    : "This automation is off. Saving keeps it off; arm it from the Automations workbench when ready.";
}

/** The trigger step's caption about what saving does. "Saving does not turn
 * on the automation" is only true for a new or disarmed rule; for an armed
 * rule, saving changes what a live automation does right away. */
export function triggerStepSaveCaption(rule: OperationalRule | null): string {
  if (!rule) {
    return "Saving does not turn on the automation. You can review it in the workbench first.";
  }
  return rule.enabled
    ? "This automation is armed. Saving applies these changes to the live automation immediately."
    : "This automation is off. Saving does not turn it on; arm it from the Automations list when ready.";
}

const OUTCOME_VERBS: Record<string, string> = {
  succeeded: "succeeds",
  failed: "fails",
  cancelled: "is cancelled",
};

function configString(
  config: Record<string, unknown>,
  key: string,
): string | null {
  const value = config[key];
  return typeof value === "string" && value.trim() ? value : null;
}

/** "When <trigger>", used by the trigger step's sentence and the review
 * step's Trigger row. For an ``operation_outcome`` trigger it names the
 * watched action (or "any action" when none is chosen, which is what the
 * dispatcher then matches); a property trigger names the property. */
export function triggerClause(
  draft: OperationalRuleWrite,
  actions: ActionNode[],
  entityTypes: EntityType[],
): string {
  const config = draft.trigger_config ?? {};
  const state = configString(config, "state");
  switch (draft.trigger_kind) {
    case "state_entered":
      return state
        ? `When an object enters ${state}`
        : "When an object enters the chosen state";
    case "state_dwell": {
      const seconds = Number(config.threshold_seconds ?? 0);
      if (!state) return "When an object stays in the chosen state";
      return seconds > 0
        ? `When an object has been in ${state} for ${formatDuration(seconds)}`
        : `When an object stays in ${state}`;
    }
    case "property_changed": {
      const property = configString(config, "property");
      return property
        ? `When ${propertyDisplayName(entityTypes, draft.entity_type, property)} changes`
        : "When a property changes";
    }
    case "operation_outcome": {
      const watchedId = configString(config, "operation_type_id");
      const watched = watchedId
        ? actions.find((item) => item.id === watchedId)
        : null;
      const subject = watched
        ? watched.display_name
        : watchedId
          ? "the watched action"
          : "any action";
      const outcome = configString(config, "outcome");
      const verb = (outcome && OUTCOME_VERBS[outcome]) || "finishes";
      return `When ${subject} ${verb}`;
    }
    case "schedule": {
      const schedule = configString(config, "schedule");
      const timezone = configString(config, "timezone") ?? "UTC";
      return schedule
        ? `On the schedule ${schedule} (${timezone})`
        : "When the schedule is reached";
    }
    default:
      return `When ${draft.trigger_kind} happens`;
  }
}

/** The trigger step's one-line description of the whole automation: what
 * wakes it and which action it runs, e.g. "When Propose assumption
 * succeeds, run Run evaluation". Naming only the rule's own action left the
 * member guessing what the trigger was watching. */
export function triggerStepSentence(
  draft: OperationalRuleWrite,
  actions: ActionNode[],
  entityTypes: EntityType[],
): string {
  const action = actions.find((item) => item.id === draft.operation_type_id);
  const runs = action ? action.display_name : "the chosen action";
  return `${triggerClause(draft, actions, entityTypes)}, run ${runs}.`;
}

/** Actions whose outcome can wake an automation on ``entityType``. The
 * dispatcher only evaluates rules for the object the finished action ran on,
 * so an action on another object type can never wake this automation. A
 * previously saved watched action is kept listed so editing never hides it. */
export function watchableActions(
  actions: ActionNode[],
  entityType: string,
  watchedId: string | null,
): ActionNode[] {
  return actions.filter(
    (item) => item.target_entity_type === entityType || item.id === watchedId,
  );
}

/** What the review step shows for one action input's binding. ``null`` means
 * omit the row entirely: an optional input with nothing bound is a normal,
 * unremarkable state, not worth a confusing "Not supplied" line. A REQUIRED
 * input left unbound is worth flagging, since it blocks the automation from
 * ever firing correctly. */
export function reviewInputRowValue(
  input: { required: boolean },
  binding: unknown,
): string | null {
  const supplied = bindingSummary(binding);
  if (supplied !== "Not supplied") return supplied;
  return input.required ? "Required — no source chosen yet" : null;
}

export const TRIGGERS = [
  ["state_entered", "Object enters a state"],
  ["state_dwell", "Object remains in a state"],
  ["property_changed", "A property changes"],
  ["operation_outcome", "An action finishes"],
  ["schedule", "A schedule is reached"],
] as const;

type TriggerKind = (typeof TRIGGERS)[number][0];

const STATE_TRIGGERS: ReadonlySet<string> = new Set(["state_entered", "state_dwell"]);

/** A world record has no states, so a rule on one cannot watch a state. */
export function triggersFor(targetType: EntityType | null) {
  return targetType?.stratum === "world"
    ? TRIGGERS.filter(([kind]) => !STATE_TRIGGERS.has(kind))
    : TRIGGERS;
}

export function defaultTriggerKind(targetType: EntityType | null): TriggerKind {
  return targetType?.stratum === "world" ? "property_changed" : "state_entered";
}

/** The trigger to keep when a rule moves to a new target type. */
export function triggerKindFor(
  current: TriggerKind,
  targetType: EntityType | null,
): TriggerKind {
  return triggersFor(targetType).some(([kind]) => kind === current)
    ? current
    : defaultTriggerKind(targetType);
}

export const RULE_STEPS = [
  "Choose what the automation does",
  "Choose when it wakes",
  "Bind inputs and automation",
  "Review before saving",
] as const;
