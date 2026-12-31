/** Shape returned by POST /api/auth/login and GET /api/auth/me */
export interface User {
  user_id: string;
  email: string;
  display_name: string;
  is_admin: boolean;
  tenant_id?: string | null;
  organizations?: Record<string, string>;
  organization_origin?: string | null;
  force_password_change?: boolean;
}

/** Whether the web app may send product analytics, and record sessions. */
export interface AnalyticsSettings {
  enabled: boolean;
  session_replay: boolean;
  plan: string | null;
  billing_state: string | null;
  self_serve: boolean;
}

/** Standard error envelope from the API. */
export interface ApiError {
  status: number;
  message: LocalizedText;
  detail?: string;
  rawDetail?: unknown;
  body?: unknown;
}

/** Categories of ingest data routed by per-connector mode. */
export type DataCategory =
  "documents" | "spreadsheets" | "images" | "audio" | "video" | "other";

export type DocumentsMode = "off" | "extract";
export type SpreadsheetsMode = "off" | "tables";
export type RegisterMode = "off" | "register";

/** Per-category processing modes for a connector. */
export interface IngestConfig {
  documents: DocumentsMode;
  spreadsheets: SpreadsheetsMode;
  images: RegisterMode;
  audio: RegisterMode;
  video: RegisterMode;
  other: RegisterMode;
}

export interface IngestOverrides {
  folders?: Record<string, Partial<IngestConfig>>;
  sources?: Record<string, Partial<IngestConfig>>;
}

/** Selectable scope inside a Google Drive connector. */
export interface DriveScope {
  /** Regular folder ID (in My Drive or inside a shared drive). */
  folder_id?: string;
  /** Shared drive ID. Required when targeting anything inside a shared drive. */
  drive_id?: string;
  /** Per-category ingest config. Missing categories take backend defaults. */
  ingest?: Partial<IngestConfig>;
  /** Folder-path and provider-source overrides layered over ingest. */
  ingest_overrides?: IngestOverrides;
}

/** Shape returned by connector admin APIs used inside pipeline nodes.
 *
 *  `connector_type` is `string` rather than a literal union because
 *  the backend lists every registered source — we intentionally don't
 *  gate on type-system-enforced exhaustiveness
 *  here. Per-type runtime branches (e.g. the Drive folder picker)
 *  do their own equality check. */
/** Minimal project shape returned by `GET /admin/projects`. Used by
 *  every admin page that needs a project picker. Multiple consumers
 *  had local copies of this shape; canonicalising here so they stay
 *  in sync. */
export interface AdminProject {
  id: string;
  name: string;
  tenant_id?: string | null;
}

export interface AdminConnector {
  id: string;
  project_id: string;
  project_name: string;
  connector_type: string;
  display_name: string;
  status: "active" | "error" | "disconnected";
  last_sync_at: string | null;
  consecutive_failures: number;
  last_error_at: string | null;
  last_error_kind: string | null;
  /** Most recent failed IngestionJob's truncated error message,
   *  surfaced so the operator can see the actual upstream rejection
   *  rather than just the categorical kind label. Already stripped
   *  of credentials by `Source.categorize_error`. */
  last_error_message: string | null;
  /** Fixable cause of that failed job, e.g. `ai_not_configured`. Null when
   *  the failure has no such cause. */
  last_error_code: string | null;
  /** Drive uses `DriveScope`; other sources stash their own shape. */
  config_json: Record<string, unknown> | null;
  /** Snapshot of the most recent sync's `IngestionJob.result_details`.
   *  `null` until the first sync; `{}` when a sync ran cleanly with
   *  nothing to reconcile. The `reconciliation` sub-dict only lists
   *  non-zero counters (renamed/moved/restored/etc.). */
  last_sync_summary: ConnectorSyncSummary | null;
  created_at: string;
  ingestion_status?: ConnectorIngestionStatus;
}

export interface ConnectorSyncSummary {
  reconciliation?: ConnectorSyncReconciliation;
  /** Notes about a sync that still succeeded, such as data the login was not
   *  allowed to read. A later sync without them clears them. */
  warnings?: ConnectorSyncWarning[];
  /** Names of the chosen files the sync read, by id, as the provider gave them. */
  chosen_names?: Record<string, string>;
  /** Chosen items the provider refused, which the sync skipped. Each also has
   *  a ``configured_item_unreadable`` entry in ``warnings``. */
  skipped_items?: ConnectorSkippedItem[];
}

export interface ConnectorSkippedItem {
  /** What the provider calls it, such as "file" or "Slack channel". */
  kind: string;
  /** The identifier from the connection's settings. */
  item: string;
  /** What happened and what to do about it. */
  reason: string;
  /** How people know the item, when the provider named it. */
  label?: string;
  /** The provider account the sync read as when it was refused. */
  login?: string;
}

export interface ConnectorSyncWarning {
  /** Stable identifier, for example `asana_reconnect_for_teams`. */
  code: string;
  /** Plain-language note for the operator, written by the source. */
  message: string;
}

export interface ConnectorSyncReconciliation {
  metadata_updated?: number;
  renamed?: number;
  moved?: number;
  provider_id_changed?: number;
  restored?: number;
  archived_missing?: number;
}

export interface ConnectorRecentFailure {
  document_id: string;
  title: string;
  kind: string;
  mime_type: string;
  /** Free-form reason captured by the failing handler. May be null
   *  for legacy rows that pre-date the processing_error column. */
  processing_error: string | null;
  updated_at: string;
}

/** One transform-node execution that ran downstream of a connector
 *  sync, mirroring the backend ``DownstreamTransformRunSummary``.
 *  Populated for sync runs whose IngestionJob completion triggered at
 *  least one ``transform_run`` node in an attached managed pipeline. */
export interface DownstreamTransformRunSummary {
  run_id: string;
  run_node_id: string;
  pipeline_definition_id: string;
  pipeline_name: string;
  /** Null when the transform was archived/deleted after the run.
   *  ``transform_name`` falls back to ``node_key`` in that case. */
  transform_id: string | null;
  transform_name: string;
  node_key: string;
  status: string;
  attempt_count: number;
  /** Rows produced by the transform; null when the executor didn't
   *  report a count (e.g. node was skipped or failed pre-execution). */
  row_count: number | null;
  error_message: string | null;
  skipped_reason: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface ConnectorSyncRun {
  job_id: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  /** Wall-clock seconds between started_at and completed_at. Null for
   *  in-flight jobs and pre-0143 jobs that were never timestamped. */
  duration_seconds: number | null;
  total_files: number;
  processed_files: number;
  skipped_files: number;
  failed_files: number;
  error_message: string | null;
  /** Fixable cause of a failed sync, e.g. `ai_not_configured`. */
  error_code: string | null;
  /** Transform_run nodes that fired downstream of this sync via a
   *  connector_completion trigger. Empty when no downstream pipelines
   *  are attached, or when triggers fired but no transform nodes were
   *  part of the run. */
  downstream_transform_runs: DownstreamTransformRunSummary[];
}

export interface ConnectorIngestionStatus {
  registered_media: number;
  registered_images: number;
  registered_audio: number;
  registered_video: number;
  registered_other_media: number;
  extracted_transcripts: number;
  pending_processing: number;
  failed_processing: number;
  recent_failures?: ConnectorRecentFailure[];
}

// ---------------------------------------------------------------------------
// Connector type metadata (powers the schema-driven Add Connector dialog)
// ---------------------------------------------------------------------------

/** Marker key the backend ConfigSpec uses to flag fields that must be
 *  rendered as masked password inputs. Mirrors `SECRET_MARKER` in
 *  `backend/core/connectors/sources/spec.py`. */
export const CONNECTOR_SECRET_MARKER = "x-lodge-secret";

/** Single field schema inside a ConfigSpec config_schema/credentials_schema.
 *  Constrained to the JSON Schema subset documented in spec.py — anything
 *  outside this shape will trip the SchemaForm fallback. */
export interface ConnectorFieldSchema {
  type: "string" | "number" | "integer" | "boolean" | "object" | "array";
  title?: string;
  description?: string;
  default?: unknown;
  format?: "email" | "date" | "uri" | "password" | "textarea" | "uuid";
  enum?: string[];
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  /** Allowed for `type: "array"`; must be `{type: "string"}` with optional enum. */
  items?: { type: "string"; enum?: string[] };
  /** Allowed for `type: "object"`; one level of nesting only. */
  properties?: Record<string, ConnectorFieldSchema>;
  required?: string[];
  /** Show the field only while each named sibling field holds one of the listed values. */
  "x-lodge-visible-when"?: Record<string, string[]>;
  /** Guided-control hint: resolve options from live project vocabulary. */
  "x-lodge-picker"?:
    | "entity_type"
    | "entity_types"
    | "property_filters"
    | "linked_to"
    | "video"
    | "object_state"
    | "operation_type"
    | "function"
    | "agent_task"
    | "writable_connection"
    | "notification_connection"
    | "model"
    | "model_version"
    | "approved_model_version"
    | "compute_profile"
    | "version_compute_profile"
    | "datatable"
    | "datatables"
    | "mapping_template"
    | "upstream_node"
    | "named_values"
    | "quality_rule"
    | "webhook_subscription"
    | "alert_channel";
  /** The setting may instead read a field of the trigger payload (`{"$trigger": "<field>"}`). */
  "x-lodge-trigger-bindable"?: boolean;
  /** What leaving the setting empty means, shown as the picker's empty choice. */
  "x-lodge-empty-label"?: string;
  /** Names a named-values setting may not use because the pipeline sets them. */
  "x-lodge-reserved-names"?: string[];
  /** Marks the field as a credential to be masked in the UI. */
  [CONNECTOR_SECRET_MARKER]?: boolean;
}

/** Top-level schema container — always `type: "object"`. */
export interface ConnectorSchema {
  type: "object";
  title?: string;
  description?: string;
  properties?: Record<string, ConnectorFieldSchema>;
  required?: string[];
}

/** Shape returned by GET /api/connectors/types/{type}.
 *  Mirrors `ConfigSpec` in backend/core/connectors/sources/spec.py. */
export interface ConnectorTypeSpec {
  connector_type: string;
  display_name: string;
  documentation_url: string | null;
  config_schema: ConnectorSchema;
  credentials_schema: ConnectorSchema;
  supports_oauth: boolean;
  /** Signs in with the provider but also accepts the key in credentials_schema. */
  api_key_alternative?: boolean;
  oauth_provider_key: string | null;
  features: Record<string, unknown>;
  handler_categories: string[];
  /** Plain-language steps shown beside the connection form, when the provider has any. */
  setup_guide?: ConnectorSetupGuide | null;
  /** Whether a saved connection can have provider-side setup left (GET /connectors/{id}/setup). */
  has_connection_setup: boolean;
  /** Whether an organization must be enabled first (GET /connectors/types/{type}/eligibility). */
  has_eligibility_check: boolean;
  /** Record types a connection of this type can create or update; empty when read-only. */
  write_record_types: ConnectorWriteRecordType[];
  /** Config keys that choose what a connection reads (entities, channels, feeds…). */
  scope_fields: string[];
  /** Config keys that change with the key or sign-in, not with the other settings. */
  fixed_settings?: string[];
  /** Sign-in schemes chosen by a config key; unset when the type has one way to sign in. */
  auth?: ConnectorAuthSchemes | null;
}

/** What one sign-in scheme needs; mirrors `AuthScheme` in sources/spec.py. */
export interface ConnectorAuthScheme {
  title: string;
  settings: string[];
  optional_settings: string[];
  credentials: string[];
}

/** Mirrors `AuthSchemes` in sources/spec.py. */
export interface ConnectorAuthSchemes {
  selector: string;
  schemes: Record<string, ConnectorAuthScheme>;
}

/** GET /api/connectors/{id}/credentials. Never carries a secret value. */
export interface ConnectorCredentialsStatus {
  connector_id: string;
  connector_type: string;
  sign_in: "fields" | "provider" | "none";
  can_edit: boolean;
  edit_blocked_reason: string | null;
  saved: string[];
  unreadable: boolean;
  auth_settings: Record<string, unknown>;
  last_problem: string | null;
}

/** The connection test run after POST /api/connectors/{id}/credentials. */
export interface ConnectionTestResult {
  ok: boolean;
  tested: boolean;
  kind: string | null;
  message: string | null;
  detail: string | null;
}

/** Guided steps for a first-time user; mirrors `SetupGuide` in sources/spec.py. */
export interface ConnectorSetupGuide {
  console_url?: string | null;
  console_label?: string | null;
  steps: string[];
}

/** Provider-side setup remaining on a saved connection. */
export interface ConnectionSetupItem {
  key: string;
  label: string;
  value: string | null;
  instructions: string;
  status: "done" | "todo" | "unavailable";
  can_apply: boolean;
  /** A value only the provider can show (a key it displays once), pasted by the user. */
  input?: { secret: boolean; placeholder?: string };
  problem?: string;
}

/** Form value shape for the schema-driven AddConnectorDialog. The
 *  contents are validated against a `ConnectorSchema` at submit time
 *  and re-validated by the backend's source-specific config checker. */
export type SchemaFormValue = Record<string, unknown>;

/** Shape returned by GET /api/connectors/{id}/drive/folders */
export interface DriveFolder {
  id: string;
  name: string;
}

export interface DriveFolderPage {
  folders: DriveFolder[];
  next_page_token: string | null;
}

/** Shape returned by GET /api/connectors/{id}/drive/shared-drives */
export interface SharedDrive {
  id: string;
  name: string;
}

export interface SharedDrivePage {
  drives: SharedDrive[];
  next_page_token: string | null;
}

export type * from "./adminTypes";

export type * from "./syncPreviewTypes";

import type { ConnectorWriteRecordType } from "./connectorWriteTypes";
import type { LocalizedText } from "@/lib/i18n";
