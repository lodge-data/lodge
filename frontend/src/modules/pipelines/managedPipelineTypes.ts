import type { TransformCreatePayload, TransformSummary } from "@/modules/transforms/api";

export interface ManagedPipelineDefinitionSummary {
  id: string;
  project_id: string;
  name: string;
  triggers_enabled: boolean;
  workspace_kind: "workflow_automation" | null;
  active_version: number;
}

export interface ManagedPipelineDependencySpec {
  node_key: string;
  required?: boolean;
  on_failure?: string;
  include_upstream?: boolean;
}

export interface ManagedPipelineNodeSpec {
  node_key: string;
  node_type: string;
  display_name?: string | null;
  config?: Record<string, unknown>;
  dependencies?: ManagedPipelineDependencySpec[];
  position?: Record<string, unknown>;
  enabled?: boolean;
}

export interface ManagedPipelineTriggerSpec {
  trigger_key: string;
  trigger_type: string;
  display_name?: string | null;
  config?: Record<string, unknown>;
  enabled?: boolean;
  next_fire_at?: string | null;
}

export interface WorkflowAgentTaskRead {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  goal_prompt: string;
  tool_policy: Record<string, unknown>;
  input_schema: Array<Record<string, unknown>>;
  output_contract: Record<string, unknown>;
  stop_condition: string | null;
}

export interface WorkflowAgentTaskUpdatePayload {
  goal_prompt?: string;
  description?: string | null;
  stop_condition?: string | null;
  output_contract?: Record<string, unknown>;
  tool_policy?: Record<string, unknown>;
}

export interface ManagedPipelineNodeRead {
  id: string;
  definition_id: string;
  project_id: string;
  node_key: string;
  node_type: string;
  display_name: string;
  config: Record<string, unknown>;
  dependencies: ManagedPipelineDependencySpec[];
  position: Record<string, unknown>;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface ManagedPipelineTriggerRead {
  id: string;
  definition_id: string;
  project_id: string;
  trigger_key: string;
  trigger_type: string;
  display_name: string;
  config: Record<string, unknown>;
  enabled: boolean;
  last_fire_at: string | null;
  next_fire_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExternalTriggerStatus {
  trigger_id: string;
  endpoint_path: string;
  provisioned: boolean;
  secret_hint: string | null;
}

export interface ExternalTriggerProvision extends ExternalTriggerStatus {
  secret: string;
  signature_header: string;
  timestamp_header: string;
  event_id_header: string;
}

export interface ExternalTriggerDelivery {
  id: string;
  trigger_id: string;
  event_id: string;
  status: string;
  run_id: string | null;
  payload_sha256: string;
  error: string | null;
  created_at: string;
}

export interface ExternalTriggerTestResult {
  delivery_id: string | null;
  run_id: string;
  event_id: string;
  duplicate: boolean;
}

export interface ManagedPipelineDefinition extends ManagedPipelineDefinitionSummary {
  description: string | null;
  owner_id: string | null;
  /** The shared folder outputs land in; null lands them beside the pipeline. */
  output_folder_id?: string | null;
  retry_policy: Record<string, unknown>;
  freshness_policy: Record<string, unknown>;
  test_scenarios: ManagedPipelineTestScenario[];
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  nodes: ManagedPipelineNodeRead[];
  triggers: ManagedPipelineTriggerRead[];
}

export interface ManagedPipelineTestAssertion {
  id: string;
  label: string;
  node_key: string;
  metric: "status" | "row_count" | "operation_runs" | "output_count";
  operator: "equals" | "at_least" | "at_most";
  expected: string | number;
}

export interface ManagedPipelineTestScenario {
  id: string;
  name: string;
  trigger_payload: Record<string, unknown>;
  assertions: ManagedPipelineTestAssertion[];
}

export interface FunctionRead {
  id: string;
  name: string;
  description: string | null;
  settings_schema: Record<string, unknown>;
  input_schema: Array<Record<string, unknown>>;
  output_schema: Array<Record<string, unknown>>;
  package_requirements: string[];
  package_requests?: Array<{
    id: string;
    package_name: string;
    version_specifier: string | null;
    status: string;
    reviewed_by?: string | null;
    reviewed_at?: string | null;
  }>;
  source_code: string;
  created_at: string;
  updated_at: string;
}

export interface FunctionDryRunResult {
  function_id: string;
  dry_run: true;
  materialized: false;
  manifest: Record<string, unknown>;
}

export interface ManagedPipelineNodePort {
  key: string;
  label: string;
  asset_kind: string;
  direction: "input" | "output";
  cardinality: "one" | "many";
  required: boolean;
  binding_config_key: string | null;
}

export interface ManagedPipelineNodeTypeDefinition {
  key: string;
  node_type: string;
  category:
    | "connector"
    | "agent"
    | "function"
    | "operation"
    | "transform"
    | "ontology"
    | "resolution"
    | "quality"
    | "notification"
    | "output";
  label: string;
  description: string;
  icon: string;
  color: string;
  draft_config_schema: Record<string, unknown>;
  executable_required_config: string[];
  optional_config: string[];
  default_config: Record<string, unknown>;
  input_ports: ManagedPipelineNodePort[];
  output_ports: ManagedPipelineNodePort[];
  emitted_events: string[];
  progress_events: string[];
  run_scopes: string[];
  materialized_asset_kinds: string[];
  runtime_handler: string | null;
  concrete_type: string | null;
  provider_status?: Record<string, unknown> | null;
}

export interface ManagedPipelineGraphOutputDataTable {
  id: string;
  display_name: string;
}

export interface ManagedPipelineOntologyContract {
  source_asset_kind: string;
  source_asset_id: string;
  target_asset_key: string;
  mode: string;
  status: string;
  components: Array<Record<string, unknown>>;
  emitted_entity_types: string[];
  resolution_policies: Record<string, Record<string, unknown>>;
  relationship_projectors: string[];
  inferred_relationship_type_ids: string[];
  blocking_errors: string[];
}

/**
 * Typed input/output asset descriptor surfaced by the backend graph
 * endpoint so the editor can show a step's declared output and a
 * downstream step's declared inputs without re-deriving them on the
 * client. Mirrors ``backend.modules.managed_pipelines.typed_io.DeclaredAsset``.
 *
 * ``asset_id`` is null when the upstream produces a set of assets that
 * can't be resolved to a single UUID at definition time (e.g. a
 * connector_sync fan-out). The UI renders these as "kind known,
 * instance not" — labelled but not deep-linkable.
 */
export interface ManagedPipelineDeclaredAsset {
  asset_kind: string;
  asset_id: string | null;
  display_name: string | null;
  column_count: number | null;
  role: string | null;
}

export interface ManagedPipelineGraphNode {
  node_key: string;
  node_type: string;
  display_name: string;
  enabled: boolean;
  config: Record<string, unknown>;
  asset_refs: Array<Record<string, unknown>>;
  last_run: Record<string, unknown> | null;
  declared_output: ManagedPipelineDeclaredAsset | null;
  declared_inputs: ManagedPipelineDeclaredAsset[];
  upstream_node_key: string | null;
  upstream_node_keys: string[];
}

export interface ManagedPipelineGraph {
  generated_at: string;
  definition_id: string;
  definition_name: string;
  definition_triggers_enabled: boolean;
  definition_version: number;
  nodes: ManagedPipelineGraphNode[];
  edges: Array<Record<string, unknown>>;
  triggers: Array<Record<string, unknown>>;
  asset_lineage_edges: ManagedPipelineAssetLineageEdge[];
  materializations: Array<Record<string, unknown>>;
  sensors: Array<Record<string, unknown>>;
  warnings: Array<Record<string, unknown>>;
  ontology_contracts: ManagedPipelineOntologyContract[];
  output_datatables: ManagedPipelineGraphOutputDataTable[];
}

export interface ManagedPipelineAssetLineageEdge {
  id: string;
  upstream_kind: string;
  upstream_id: string;
  downstream_kind: string;
  downstream_id: string;
  edge_type: string;
  edge_metadata: Record<string, unknown> | null;
}

export interface OntologyProjectionPolicyRead {
  id: string | null;
  project_id: string | null;
  source_asset_kind: string | null;
  source_asset_id: string | null;
  target_asset_key: string;
  enabled: boolean;
  mode: string;
  checkpoint_asset_keys: string[];
  stage_order: string[];
  metadata_json: Record<string, unknown>;
  created_at: string | null;
  updated_at: string | null;
}

export interface OntologyProjectionPolicyList {
  policies: OntologyProjectionPolicyRead[];
  total: number;
  truncated: boolean;
}

export interface OntologyProjectionPolicyPayload {
  project_id?: string | null;
  source_asset_kind?: string | null;
  source_asset_id?: string | null;
  target_asset_key?: string;
  enabled?: boolean;
  mode?: string;
  checkpoint_asset_keys?: string[];
  stage_order?: string[];
  metadata_json?: Record<string, unknown>;
}

export interface EntityResolutionContractRead {
  id: string;
  tenant_id: string | null;
  project_id: string;
  entity_type_name: string;
  version: number;
  enabled: boolean;
  strategy: string;
  hard_identifier_namespaces: string[];
  weak_identifier_namespaces: string[];
  splink_blocking_config: Record<string, unknown>;
  splink_comparison_config: Record<string, unknown>;
  cannot_link_rules: Record<string, unknown>[];
  survivorship_policy: Record<string, unknown>;
  candidate_storage_policy: Record<string, unknown>;
  qa_sample_size: number;
  auto_apply_confidence: number;
  review_mode: string;
  activation_gate_config: Record<string, unknown>;
  cluster_validation_policy: Record<string, unknown>;
  metadata_json: Record<string, unknown>;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface EntityResolutionContractPayload {
  project_id?: string;
  entity_type_name?: string;
  strategy?: string;
  resolution_profile?: string | null;
  hard_identifier_namespaces?: string[];
  weak_identifier_namespaces?: string[];
  identifier_role_config?: Record<string, unknown>;
  composite_key_config?: Record<string, unknown>;
  splink_blocking_config?: Record<string, unknown>;
  splink_comparison_config?: Record<string, unknown>;
  cannot_link_rules?: Record<string, unknown>[];
  survivorship_policy?: Record<string, unknown>;
  candidate_storage_policy?: Record<string, unknown>;
  qa_sample_size?: number;
  auto_apply_confidence?: number;
  review_mode?: string;
  activation_gate_config?: Record<string, unknown>;
  cluster_validation_policy?: Record<string, unknown>;
  metadata_json?: Record<string, unknown>;
  enabled?: boolean;
}

/**
 * Backend node types that can serve as a typed upstream producer for
 * the consumer kinds below. Mirrors ``UPSTREAM_PRODUCER_KINDS`` in
 * ``backend/modules/managed_pipelines/typed_io.py``.
 */
export const PIPELINE_UPSTREAM_PRODUCER_KINDS = [
  "connector_sync",
  "datatable_materialization",
  "transform_run",
  "function_run",
  "ontology_query",
  "agent_run",
  "stream_analytics",
  "geocode",
  "web_enrich",
  "property_writeback",
  "model_predict",
] as const;

/**
 * Backend node types whose ``config`` accepts ``upstream_node_key``.
 * Mirrors ``DOWNSTREAM_CONSUMER_KINDS`` in the same Python module.
 */
export const PIPELINE_DOWNSTREAM_CONSUMER_KINDS = [
  "connector_sync",
  "datatable_materialization",
  "transform_run",
  "function_run",
  "ontology_query",
  "agent_run",
  "stream_analytics",
  "geocode",
  "web_enrich",
  "notification",
  "external_webhook",
  "connector_write",
  "property_writeback",
  "model_predict",
  "model_train",
  "video_annotations",
] as const;

export type PipelineUpstreamProducerKind =
  (typeof PIPELINE_UPSTREAM_PRODUCER_KINDS)[number];
export type PipelineDownstreamConsumerKind =
  (typeof PIPELINE_DOWNSTREAM_CONSUMER_KINDS)[number];

export interface ManagedPipelineDefinitionUpdatePayload {
  name?: string;
  description?: string | null;
  owner_id?: string | null;
  output_folder_id?: string | null;
  retry_policy?: Record<string, unknown>;
  freshness_policy?: Record<string, unknown>;
  test_scenarios?: ManagedPipelineTestScenario[];
  nodes?: ManagedPipelineNodeSpec[];
  triggers?: ManagedPipelineTriggerSpec[];
}

export interface ManagedPipelineDefinitionCreatePayload {
  project_id: string;
  name: string;
  description?: string | null;
  triggers_enabled?: boolean;
  owner_id?: string | null;
  retry_policy?: Record<string, unknown>;
  freshness_policy?: Record<string, unknown>;
  test_scenarios?: ManagedPipelineTestScenario[];
  nodes?: ManagedPipelineNodeSpec[];
  triggers?: ManagedPipelineTriggerSpec[];
}

export interface PipelineNodeTransformResponse {
  definition: ManagedPipelineDefinition;
  transform: TransformSummary;
}

export interface PipelineNodeTransformCreatePayload {
  transform: TransformCreatePayload;
  operation_config_overrides?: Record<string, unknown>;
}

export interface PipelineNodeTransformBindPayload {
  transform_id: string;
  operation_config_overrides?: Record<string, unknown>;
}

export interface DownstreamTransformAttachment {
  id: string;
  definition: ManagedPipelineDefinition;
  definitionId: string;
  definitionName: string;
  definitionVersion: number;
  connectorNodeKey: string;
  nodeKey: string;
  transformId: string;
  transformName: string;
  enabled: boolean;
  publishedOnly: boolean;
  dependentNodeKeys: string[];
  canRemove: boolean;
}

export * from "./pipelineNodeConnectorTypes";
