import type {
  OperationalStateDefinition,
  OperationEffectForm,
  OperationParameterForm,
  OperationTypeSummary,
} from "./types";
import { defineSourceText } from "@/lib/i18n";
import { parseObjectReference } from "./OperationReferenceModel";

export function slugifyName(label: string): string {
  return label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

export function stateLabelMap(
  states: OperationalStateDefinition[],
): Map<string, string> {
  return new Map(
    states
      .filter((state) => state.name.trim())
      .map((state) => [state.name, state.display_name || state.name]),
  );
}

export function transitionSummary(
  allowedStates: string[],
  resultingState: string | null | undefined,
  labels: Map<string, string>,
): string {
  const label = (name: string) => labels.get(name) ?? name;
  const from = allowedStates.length
    ? allowedStates.map(label).join(" or ")
    : "Any state";
  const to = resultingState?.trim();
  return to ? `${from} → ${label(to)}` : defineSourceText("{value0}, no change", { value0: from });
}

export function actionBadges(operation: OperationTypeSummary): string[] {
  const badges: string[] = [];
  const policy = operation.approval_policy ?? {};
  if (policy.requires_approval !== false) badges.push("Needs approval");
  if (policy.allow_auto_execute === true) badges.push("Auto");
  const inputCount = countInputs(operation.parameter_schema);
  if (inputCount)
    badges.push(
      defineSourceText("{count, plural, one {# input} other {# inputs}}", {
        count: inputCount,
      }),
    );
  const effectCount = operation.effect_schema?.effects?.length ?? 0;
  if (effectCount)
    badges.push(
      defineSourceText("{count, plural, one {# effect} other {# effects}}", {
        count: effectCount,
      }),
    );
  if (operation.execution_adapter && operation.execution_adapter !== "noop") {
    badges.push(titleize(operation.execution_adapter));
  }
  return badges;
}

function countInputs(schema: Record<string, unknown> | undefined): number {
  const properties = schema?.properties;
  if (
    !properties ||
    typeof properties !== "object" ||
    Array.isArray(properties)
  ) {
    return 0;
  }
  return Object.keys(properties).length;
}

export function effectSummary(
  effect: OperationEffectForm,
  inputs: OperationParameterForm[],
): string {
  switch (effect.kind) {
    case "update_target_properties":
      return defineSourceText("Update this object{value0}", { value0: fieldsPhrase(effect) });
    case "create_entity": {
      const type = effect.entityType.trim() || "object";
      return defineSourceText("Create a new {value0}{value1}", { value0: type, value1: namedPhrase(effect.canonicalName, inputs) });
    }
    case "update_entity":
      return defineSourceText("Update {value0}{value1}{value2}", { value0: refWords(effect.entityRef, inputs), value1: exceptPhrase(effect, inputs), value2: fieldsPhrase(effect) });
    case "update_entity_state": {
      const state = effect.state.trim();
      return state
        ? defineSourceText("Move {value0}{value1} to {value2}", { value0: refWords(effect.entityRef, inputs), value1: exceptPhrase(effect, inputs), value2: state })
        : defineSourceText("Change the state of {value0}{value1}", { value0: refWords(effect.entityRef, inputs), value1: exceptPhrase(effect, inputs) });
    }
    case "create_relationship": {
      const type = effect.relationshipType.trim();
      return defineSourceText("Connect {value0} to {value1}{value2}{value3}", { value0: refWords(effect.fromRef, inputs), value1: refWords(effect.toRef, inputs), value2: exceptPhrase(effect, inputs), value3: type ? ` (${type})` : "" });
    }
    case "update_relationship": {
      const type = effect.relationshipType.trim();
      return type ? defineSourceText("Update the {value0} connection", { value0: type }) : defineSourceText("Update a connection");
    }
    case "delete_relationship": {
      const type = effect.relationshipType.trim();
      return type ? defineSourceText("Remove the {value0} connection", { value0: type }) : defineSourceText("Remove a connection");
    }
    default:
      return plainEffectLabel(effect.kind);
  }
}

function plainEffectLabel(kind: string): string {
  if (!kind.trim()) return defineSourceText("Make the requested change");
  const replacements: Record<string, string> = {
    upsert: "Create or update",
    create: "Create",
    update: "Update",
    delete: "Remove",
    entity: "record",
    entities: "records",
  };
  return kind
    .split("_")
    .filter(Boolean)
    .map((word, index) => {
      const replacement = replacements[word.toLowerCase()] ?? word;
      return index === 0 && !(word.toLowerCase() in replacements)
        ? replacement.charAt(0).toUpperCase() + replacement.slice(1)
        : replacement;
    })
    .join(" ");
}

/** Ref forms the editor's picker has no field for, read as words. */
const LIST_AND_LINK_REF_WORDS: [prefix: string, words: (source: string, inputs: OperationParameterForm[]) => string][] = [
  ["param_all:", (source, inputs) => `every object in ${inputLabel(source, inputs)}`],
  ["linked_all:", (source) => `every object linked by ${source}`],
  ["linked:", (source) => `the object linked by ${source}`],
  ["target_property_entity:", (source) => `the object in ${source}`],
];

function refWords(ref: string, inputs: OperationParameterForm[]): string {
  const parsed = parseObjectReference(ref);
  if (parsed.kind === "target") return "this object";
  if (parsed.kind === "created") return `the new ${parsed.source || "object"}`;
  if (parsed.kind === "param") return `the object from ${inputLabel(parsed.source, inputs)}`;
  for (const [prefix, words] of LIST_AND_LINK_REF_WORDS) {
    if (parsed.source.startsWith(prefix)) return words(parsed.source.slice(prefix.length), inputs);
  }
  return parsed.source;
}

/** ", except the object from Winner" for a step that leaves records out of a list. */
function exceptPhrase(effect: OperationEffectForm, inputs: OperationParameterForm[]): string {
  const excluded = effect.preserved?.exclude_refs;
  if (!Array.isArray(excluded) || !excluded.length) return "";
  const words = excluded
    .filter((ref): ref is string => typeof ref === "string")
    .map((ref) => refWords(ref, inputs));
  return words.length ? `, except ${words.join(" and ")}` : "";
}

function namedPhrase(
  canonicalName: string,
  inputs: OperationParameterForm[],
): string {
  const value = canonicalName.trim();
  if (!value) return "";
  if (value.startsWith("$") && value.length > 1) {
    return ` named from ${inputLabel(value.slice(1), inputs)}`;
  }
  if (value.startsWith("target.") && value.length > "target.".length) {
    return ` named from this object's ${value.slice("target.".length)}`;
  }
  if (value === "now()") return " named from the current time";
  if (value === "target_entity_id()") return " named from this object's ID";
  if (value === "operation_run_id()") return " named from the action run ID";
  if (value.startsWith("json:")) return " named from a fixed value";
  return ` named "${value}"`;
}

function inputLabel(name: string, inputs: OperationParameterForm[]): string {
  const input = inputs.find((item) => item.name === name);
  return input?.label.trim().replace(/\s*\(entity id\)$/i, "") || name;
}

function fieldsPhrase(effect: OperationEffectForm): string {
  const names = fieldNames(effect);
  if (!names.length) return "";
  if (names.length <= 3) return `: set ${names.join(", ")}`;
  return `: set ${names.length} fields`;
}

function fieldNames(effect: OperationEffectForm): string[] {
  const assigned = effect.propertyAssignments
    .map((assignment) => assignment.property.trim())
    .filter(Boolean);
  if (assigned.length) return assigned;
  return effect.propertiesText
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#") && line.indexOf("=") > 0)
    .map((line) => line.slice(0, line.indexOf("=")).trim())
    .filter(Boolean);
}

function titleize(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
