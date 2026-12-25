import { cleanProperties, geoBindingPayload, normalizeGeoBinding, normalizeProperties, normalizeTimeBinding } from "./schemaApi";
import type { EntityTypeDetail, GeoBinding, OntologyProperty, TimeBinding } from "./schemaApi";

export function avatarPropertyIsValid(value: string, properties: OntologyProperty[]): boolean {
  return !value || properties.some(
    (property) => property.name.trim() === value && (property.type === "url" || property.type === "string"),
  );
}

// ---------------------------------------------------------------------------
// Entity type editor state

export interface EntityDraft {
  avatarProperty: string;
  name: string;
  display_name: string;
  description: string;
  stratum: string;
  parent_type: string;
  icon: string;
  color: string;
  type_aliases: string[];
  properties: OntologyProperty[];
  /** Property names the type had when it was loaded; empty for a new type. */
  savedPropertyNames: string[];
  operationalEnabled: boolean;
  states: Array<{ name: string; terminal: boolean }>;
  initialState: string;
  geoBinding: GeoBinding;
  timeBinding: TimeBinding;
}

export function draftFromType(type: EntityTypeDetail): EntityDraft {
  return {
    avatarProperty: type.avatar_property ?? "",
    name: type.name,
    display_name: type.display_name,
    description: type.description ?? "",
    stratum: type.stratum,
    parent_type: type.parent_type ?? "",
    icon: type.icon ?? "",
    color: type.color ?? "",
    type_aliases: type.type_aliases ?? [],
    properties: normalizeProperties(type.properties),
    savedPropertyNames: normalizeProperties(type.properties).map((p) => p.name),
    operationalEnabled: Boolean(type.operational_config?.enabled),
    states: (type.operational_config?.states ?? []).map((state) => ({
      name: typeof state === "string" ? state : (state.name ?? ""),
      terminal: typeof state === "object" ? Boolean(state.terminal) : false,
    })),
    initialState: type.operational_config?.initial_state ?? "",
    geoBinding: normalizeGeoBinding(type.geo_binding),
    timeBinding: normalizeTimeBinding(type.time_binding),
  };
}

export const EMPTY_ENTITY_DRAFT: EntityDraft = {
  avatarProperty: "",
  name: "",
  display_name: "",
  description: "",
  stratum: "world",
  parent_type: "",
  icon: "",
  color: "",
  type_aliases: [],
  properties: [],
  savedPropertyNames: [],
  operationalEnabled: false,
  states: [],
  initialState: "",
  geoBinding: {},
  timeBinding: {},
};

export function entityWritePayload(draft: EntityDraft) {
  const states = draft.states
    .map((state) => ({ name: state.name.trim(), terminal: state.terminal }))
    .filter((state) => Boolean(state.name));
  return {
    display_name: draft.display_name.trim(),
    description: draft.description.trim() || null,
    icon: draft.icon.trim() || null,
    color: draft.color.trim() || null,
    parent_type: draft.parent_type.trim() || null,
    type_aliases: draft.type_aliases,
    properties: cleanProperties(draft.properties),
    operational_config: {
      enabled: draft.operationalEnabled,
      states,
      initial_state: draft.initialState.trim() || states[0]?.name || null,
    },
    geo_binding: geoBindingPayload(draft.geoBinding),
    time_binding: draft.timeBinding,
  };
}
