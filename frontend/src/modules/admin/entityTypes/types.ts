import type { LocalizedText } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { OntologyProperty } from "@/modules/admin/adminOntologyUtils";

export type Stratum = "world" | "operational";

export const STRATA: Stratum[] = ["world", "operational"];

export const STRATUM_LABELS: Record<Stratum, LocalizedText> = {
  world: defineText("World"),
  operational: defineText("Operational"),
};

export interface EntityType {
  id: string;
  tenant_id: string | null;
  project_id: string | null;
  name: string;
  display_name: string;
  description: string | null;
  icon: string | null;
  color: string | null;
  stratum: string;
  parent_type: string | null;
  properties: Record<string, unknown>[];
  operational_config: OperationalConfig;
  operation_types: OperationTypeSummary[];
  deprecated_at: string | null;
  created_at: string;
  updated_at: string;
  created_by: string | null;
}

export interface OperationTypeSummary {
  id: string;
  name: string;
  display_name: string;
  description?: string | null;
  target_entity_type?: string;
  parameter_schema?: Record<string, unknown>;
  status: string;
  allowed_source_states: string[];
  resulting_state: string | null;
  approval_policy?: Record<string, unknown>;
  side_effect_kind?: string;
  execution_adapter: string;
  adapter_config?: Record<string, unknown>;
  effect_schema?: OperationEffectSchema;
}

export interface OperationalStateDefinition {
  name: string;
  display_name?: string;
  description?: string;
  color?: string;
  icon?: string;
  terminal?: boolean;
}

export interface OperationalConfig {
  enabled?: boolean;
  initial_state?: string | null;
  states?: Array<string | OperationalStateDefinition>;
}

export interface FormState {
  name: string;
  display_name: string;
  description: string;
  icon: string;
  color: string;
  stratum: Stratum;
  parentType: string;
  properties: OntologyProperty[];
  operationalEnabled: boolean;
  operationalStates: OperationalStateDefinition[];
  initialState: string;
}

export interface OperationFormState {
  name: string;
  display_name: string;
  parameterSchema: Record<string, unknown>;
  inputs: OperationParameterForm[];
  allowedStates: string[];
  resultingState: string;
  executionAdapter: string;
  adapterConfig: Record<string, unknown>;
  approvalPolicy: Record<string, unknown>;
  requiresApproval: boolean;
  allowAutoExecute: boolean;
  effects: OperationEffectForm[];
}

export interface OperationParameterForm {
  id: string;
  name: string;
  label: string;
  type: string;
  required: boolean;
  description: string;
}

export interface OperationEffectSchema {
  version?: number;
  effects?: Array<Record<string, unknown>>;
}

export interface OperationPropertyAssignment {
  id: string;
  property: string;
  sourceKind: string;
  source: string;
}

export interface OperationEffectForm {
  id: string;
  kind: string;
  ref: string;
  entityType: string;
  canonicalName: string;
  entityRef: string;
  state: string;
  relationshipType: string;
  relationshipRef: string;
  fromRef: string;
  toRef: string;
  propertyAssignments: OperationPropertyAssignment[];
  propertiesText: string;
  /** A step the editor cannot model, kept exactly as stored and saved unchanged. */
  preserved?: Record<string, unknown>;
}

export const EMPTY_ENTITY_TYPE_FORM: FormState = {
  name: "",
  display_name: "",
  description: "",
  icon: "",
  color: "",
  stratum: "world",
  parentType: "",
  properties: [],
  operationalEnabled: false,
  operationalStates: [],
  initialState: "",
};

export const EMPTY_OPERATION_FORM: OperationFormState = {
  name: "",
  display_name: "",
  parameterSchema: { type: "object" },
  inputs: [],
  allowedStates: [],
  resultingState: "",
  executionAdapter: "noop",
  adapterConfig: {},
  approvalPolicy: {},
  requiresApproval: true,
  allowAutoExecute: false,
  effects: [],
};

export const EMPTY_OPERATION_EFFECT_FORM: OperationEffectForm = {
  id: "",
  kind: "update_target_properties",
  ref: "",
  entityType: "",
  canonicalName: "",
  entityRef: "target",
  state: "",
  relationshipType: "",
  relationshipRef: "",
  fromRef: "target",
  toRef: "target",
  propertyAssignments: [],
  propertiesText: "",
};
