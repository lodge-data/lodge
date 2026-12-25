/**
 * Public API response and request types shared across @lodge-labs/cli modules.
 */

export interface AuthMeResponse {
  id?: string;
  user_id?: string;
  email: string;
  display_name?: string;
  tenant_id?: string | null;
  granted_scopes?: string[] | null;
  granted_project_ids?: string[] | null;
}

export interface ProjectSummary {
  id: string;
  name: string;
  description?: string | null;
}

export interface ProjectSetupResponse {
  project_id?: string;
  goal?: string | null;
  [key: string]: unknown;
}

export interface AgentInstructionsResponse {
  topic: string | null;
  available_topics: string[];
  markdown: string;
}

export interface EffectiveProperty {
  name: string;
  display_name?: string;
  type?: string;
  data_type?: string;
  required?: boolean;
  nullable?: boolean;
  description?: string | null;
  enum_values?: string[] | null;
  values?: string[] | null;
  is_timeseries?: boolean;
  timeseries?: boolean;
}

export interface EffectiveTypeRead {
  name: string;
  display_name: string;
  source: string;
  library_id?: string | null;
  deprecated: boolean;
  properties: EffectiveProperty[];
  extras?: Record<string, unknown>;
}

export interface EffectiveOntologyResponse {
  project_id: string;
  entity_types: EffectiveTypeRead[];
  relationship_types: EffectiveTypeRead[];
}

export interface OperationTypeRead {
  id: string;
  name: string;
  display_name: string;
  description?: string | null;
  target_entity_type: string;
  parameter_schema?: Record<string, unknown>;
  allowed_source_states?: string[];
  resulting_state?: string | null;
  approval_policy?: Record<string, unknown>;
  archived_at?: string | null;
}

export interface OperationRunSummary {
  id: string;
  operation_type_id?: string;
  operation_type_name?: string;
  status: string;
}

export interface AppWorkspaceSummary {
  id: string;
  project_id: string;
  project_branch_id?: string | null;
  name: string;
  description?: string | null;
  revision: number;
  updated_at?: string;
}

export interface AppSourceFinding {
  kind: string;
  path: string;
  message: string;
}

export interface AppPrivateDependency {
  asset_kind: string;
  asset_id: string;
  name?: string | null;
}

export interface AppWorkspaceRead extends AppWorkspaceSummary {
  source_files: Record<string, string>;
  source_directories: string[];
  dependencies: Record<string, string>;
  writeback_warnings?: string[];
  private_dependencies?: AppPrivateDependency[];
}

export interface AppWorkspaceUpdateResult extends AppWorkspaceRead {
  source_findings?: AppSourceFinding[];
  source_findings_guidance?: string | null;
  changed_paths?: string[];
  deleted_paths?: string[];
}

export interface AppBuildRead {
  job_id: string;
  workspace_id: string;
  revision: number;
  status: string;
  phase: string;
  message: string;
  error?: string | null;
  warnings?: string[];
}

export interface AppBuildPublicationRead {
  writeback_warnings?: string[];
  url?: string | null;
  publication?: {
    token?: string;
    access_mode?: string;
  } | null;
}

export interface ProjectBranchRead {
  id: string;
  name: string;
  status: string;
  description?: string | null;
  updated_at?: string;
}

export interface BranchChangeRead {
  id: string;
  resource_kind: string;
  resource_id: string;
  display_name?: string | null;
  change_type: string;
  staged?: boolean;
  summary?: string | null;
}

export interface ExternalAppRead {
  id: string;
  app_id?: string;
  name: string;
  project_id: string;
}

export interface FunctionPackageRequestRead {
  id: string;
  package_name: string;
  version_specifier?: string | null;
  status: string;
}

export interface ProjectFunctionRead {
  id: string;
  name: string;
  description?: string | null;
  settings_schema?: Record<string, unknown>;
  input_schema?: Array<Record<string, unknown>>;
  output_schema?: Array<Record<string, unknown>>;
  package_requirements: string[];
  package_requests?: FunctionPackageRequestRead[];
  source_code: string;
  created_at?: string;
  updated_at?: string;
}

export interface FunctionDryRunOutput {
  asset_kind: string;
  rows?: Array<Record<string, unknown>> | null;
  [key: string]: unknown;
}

export interface FunctionDryRunManifest {
  outputs: FunctionDryRunOutput[];
  [key: string]: unknown;
}

export interface FunctionDryRunResponse {
  function_id: string;
  dry_run: boolean;
  materialized: boolean;
  manifest: FunctionDryRunManifest;
}

export interface FunctionPreviewStatusRead {
  id: string;
  function_id: string;
  status: string;
  phase: string;
  error?: string | null;
  cancel_requested?: boolean;
  manifest?: FunctionDryRunManifest | null;
}
