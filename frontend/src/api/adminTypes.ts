import type { LocalizedText } from "@/lib/i18n";

export type ModelClientType =
  "openai_compat" | "responses_websocket" | "chatgpt_codex" | "native";

/** Shape returned by GET /api/admin/providers */
export interface ProviderInfo {
  name: string;
  display_name: string;
  default_api_base: string;
  client_type: ModelClientType;
  configured: boolean;
  api_base: string | null;
}

/** Shape returned by GET /api/admin/tables */
export interface AdminDataTable {
  id: string;
  project_id: string;
  project_name: string;
  display_name: string;
  pg_table_name: string;
  columns: { name: string; type: string }[];
  row_count: number;
  source_filename: string;
  source_path: string | null;
  connector_config_id: string | null;
  connector_display_name: string | null;
  status: string;
  created_at: string;
}

/** Shape returned by GET /api/admin/models */
export interface LLMModel {
  id: string;
  provider: string;
  model_id: string;
  display_name: string;
  context_window: number | null;
  input_price_per_1m: number | null;
  output_price_per_1m: number | null;
  supports_tools: boolean;
  supports_embedding: boolean;
  supports_vision: boolean;
  supports_reasoning: boolean;
  embedding_dimensions: number | null;
  client_type: ModelClientType;
  source: "builtin" | "fetched" | "manual";
  enabled: boolean;
  /** When the catalog sync found the provider no longer offers this model. */
  retired_at: string | null;
  available: boolean;
  /** Lodge-paid AI refuses this model until it has input and output prices. */
  pricing_needed: boolean;
}

export interface ModelCatalogProviderOutcome {
  status: "listed" | "failed" | "not_configured";
  listed?: number;
  error?: string;
}

/** The change report one catalog sync recorded. Model refs are provider:model. */
export interface ModelCatalogSyncResult {
  providers: Record<string, ModelCatalogProviderOutcome>;
  catalogs: { sources: string[]; errors: string[] };
  /** Why the run counts as incomplete: failed providers, or every catalog failing. */
  problems: string[];
  added: string[];
  pricing_needed: string[];
  updated: string[];
  retired: string[];
  relisted: string[];
  pinned_unlisted: string[];
}

/** One registered scheduled task and its state, as /api/admin/scheduled-tasks returns it. */
export interface ScheduledTask {
  task_name: string;
  description: LocalizedText;
  cron: string;
  enabled: boolean;
  default_cron: string;
  default_enabled: boolean;
  cron_override: string | null;
  enabled_override: boolean | null;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  last_duration_ms: number | null;
  progress_phase: string | null;
  progress_message: string | null;
  progress_current: number | null;
  progress_total: number | null;
  progress_updated_at: string | null;
  cancel_requested_at: string | null;
  next_run_at: string | null;
}

/** Shape returned by GET /api/admin/models/sync */
export interface ModelCatalogSyncStatus {
  task: ScheduledTask;
  /** A run that could not start its sync records only the error. */
  last_result: ModelCatalogSyncResult | { error: string } | null;
  last_result_at: string | null;
}

export interface LLMModelCreate {
  provider: string;
  model_id: string;
  display_name: string;
  context_window?: number | null;
  input_price_per_1m?: number | null;
  output_price_per_1m?: number | null;
  supports_tools?: boolean;
  supports_embedding?: boolean;
  supports_vision?: boolean;
  supports_reasoning?: boolean;
  embedding_dimensions?: number | null;
  client_type?: ModelClientType;
}
