import { normalizeProperties } from "@/modules/admin/adminOntologyUtils";
import { STRATA } from "./types";
import type {
  EntityType,
  FormState,
  OperationalConfig,
  OperationalStateDefinition,
  Stratum,
} from "./types";

function toStratum(value: string | null | undefined): Stratum {
  return STRATA.includes(value as Stratum) ? (value as Stratum) : "world";
}

export function formFromItem(item: EntityType): FormState {
  const states = stateDefinitions(item.operational_config);
  return {
    name: item.name,
    display_name: item.display_name,
    description: item.description ?? "",
    icon: item.icon ?? "",
    color: item.color ?? "",
    stratum: toStratum(item.stratum),
    parentType: item.parent_type ?? "",
    properties: normalizeProperties(item.properties),
    operationalEnabled: Boolean(item.operational_config?.enabled),
    operationalStates: states,
    initialState: item.operational_config?.initial_state || states[0]?.name || "",
  };
}

export function stateNames(config: OperationalConfig | null | undefined): string[] {
  return stateDefinitions(config).map((state) => state.name);
}

export function stateDefinitions(
  config: OperationalConfig | null | undefined,
): OperationalStateDefinition[] {
  return (config?.states ?? [])
    .map((state) => {
      if (typeof state === "string") {
        return { name: state, display_name: titleizeState(state) };
      }
      return {
        name: state.name,
        display_name: state.display_name || titleizeState(state.name),
        description: state.description || "",
        color: state.color || "",
        icon: state.icon || "",
        terminal: Boolean(state.terminal),
      };
    })
    .filter((state) => Boolean(state.name));
}

export function operationalConfigFromForm(form: FormState): OperationalConfig {
  const states = form.operationalStates
    .map((state) => ({
      name: state.name.trim(),
      display_name: state.display_name?.trim() || titleizeState(state.name.trim()),
      description: state.description?.trim() || undefined,
      color: state.color?.trim() || undefined,
      icon: state.icon?.trim() || undefined,
      terminal: Boolean(state.terminal),
    }))
    .filter((state) => Boolean(state.name));
  return {
    enabled: form.operationalEnabled,
    states,
    initial_state: form.initialState.trim() || states[0]?.name || null,
  };
}

export function withWorkflowEnabled(form: FormState, enabled: boolean): FormState {
  const states = form.operationalStates.length
    ? form.operationalStates
    : [newWorkflowState("new")];
  return {
    ...form,
    operationalEnabled: enabled,
    operationalStates: states,
    initialState: form.initialState || states[0]?.name || "",
  };
}

export function withAddedState(form: FormState): FormState {
  const nextName = nextStateName(form.operationalStates);
  return {
    ...form,
    operationalStates: [...form.operationalStates, newWorkflowState(nextName)],
    initialState: form.initialState || nextName,
  };
}

export function withUpdatedState(
  form: FormState,
  index: number,
  patch: Partial<OperationalStateDefinition>,
): FormState {
  const previousName = form.operationalStates[index]?.name;
  const states = form.operationalStates.map((state, stateIndex) =>
    stateIndex === index ? { ...state, ...patch } : state,
  );
  const nextName = states[index]?.name || "";
  return {
    ...form,
    operationalStates: states,
    initialState:
      form.initialState === previousName ? nextName : form.initialState,
  };
}

export function withRemovedState(form: FormState, index: number): FormState {
  const removedName = form.operationalStates[index]?.name;
  const states = form.operationalStates.filter(
    (_, stateIndex) => stateIndex !== index,
  );
  return {
    ...form,
    operationalStates: states,
    initialState:
      form.initialState === removedName
        ? states[0]?.name || ""
        : form.initialState,
  };
}

function newWorkflowState(name: string): OperationalStateDefinition {
  return {
    name,
    display_name: titleizeState(name),
    description: "",
    color: "",
    icon: "",
    terminal: false,
  };
}

function nextStateName(states: OperationalStateDefinition[]): string {
  const names = new Set(states.map((state) => state.name));
  let index = states.length + 1;
  let candidate = `state_${index}`;
  while (names.has(candidate)) {
    index += 1;
    candidate = `state_${index}`;
  }
  return candidate;
}

function titleizeState(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
