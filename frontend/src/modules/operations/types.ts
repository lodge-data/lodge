export interface OperationsWorkspaceRead {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  settings_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface StatePill {
  name: string;
  display_name: string;
  color?: string | null;
  terminal: boolean;
}

export interface ObjectNode {
  name: string;
  display_name: string;
  icon: string | null;
  stratum: string;
  enabled: boolean;
  states: StatePill[];
}

export interface WorldNode {
  name: string;
  display_name: string;
  icon: string | null;
  stratum: string;
  states: StatePill[];
}

export interface ResolvedTarget {
  ref: string;
  entity_type: string | null;
  stratum: string | null;
  is_operational: boolean;
}

export interface ModelEffect {
  verb: string;
  ref: string;
  target: ResolvedTarget;
  state?: string | null;
  relationship_type?: string | null;
  from_target?: ResolvedTarget | null;
  to_target?: ResolvedTarget | null;
}

export interface ActionNode {
  id: string;
  name: string;
  display_name: string;
  description: string | null;
  target_entity_type: string;
  parameter_schema: Record<string, unknown>;
  allowed_source_states: string[];
  resulting_state: string | null;
  approval_policy: Record<string, unknown>;
  side_effect_kind: string;
  execution_adapter: string;
  adapter_config: Record<string, unknown>;
  effect_schema: Record<string, unknown>;
  status: string;
  requires_approval: boolean;
  effects: ModelEffect[];
}

export interface ModelEdge {
  id: string;
  kind: string;
  source: string;
  target: string;
  verbs: string[];
  states: string[];
  relationship_types: string[];
  label: string;
}

export interface OperationalModel {
  objects: ObjectNode[];
  world_types: WorldNode[];
  actions: ActionNode[];
  edges: ModelEdge[];
}

export interface RuntimeObjectType {
  name: string;
  display_name: string;
  icon: string | null;
  states: StatePill[];
  loaded_count: number;
  open_operation_count: number;
  pending_approval_count: number;
}

export interface RuntimeOperationRun {
  id: string;
  operation_type_id: string;
  operation_name: string | null;
  operation_display_name: string | null;
  status: string;
  error: string | null;
  created_at: string;
  updated_at: string;
  approved_at: string | null;
  executed_at: string | null;
}

export interface RuntimeRelatedEntity {
  relationship_id: string;
  relationship_type: string;
  direction: "incoming" | "outgoing" | string;
  entity_id: string;
  entity_type: string;
  entity_type_display_name: string;
  entity_type_icon: string | null;
  entity_stratum: string;
  canonical_name: string | null;
  /** Serve URL for the entity's own picture, batched with the panel. */
  avatar_url: string | null;
  relationship_properties: Record<string, unknown>;
  policy: Record<string, unknown> | null;
}

export interface RuntimeObject {
  id: string;
  entity_type: string;
  entity_type_display_name: string;
  canonical_name: string | null;
  state: string | null;
  state_display_name: string;
  state_visibility: "accessible" | "withheld";
  state_context: Record<string, unknown>;
  properties: Record<string, unknown>;
  policy: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  open_operation_count: number;
  pending_approval_count: number;
  latest_operation: RuntimeOperationRun | null;
  related_entities: RuntimeRelatedEntity[];
  related_entities_truncated: boolean;
}

export interface OperationsRuntime {
  object_types: RuntimeObjectType[];
  objects: RuntimeObject[];
  truncated: boolean;
}
