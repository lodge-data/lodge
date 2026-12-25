import type { DataCategory, IngestConfig, IngestOverrides } from "./types";

/** A single file's state inside a sync preview. */
export interface StructuredTableGroup {
  kind: "workbook" | "csv_bundle";
  key: string;
  label: string;
  folder_path: string;
  file_count: number;
  total_bytes?: number;
  file_index?: number;
}

export interface SyncPreviewFile {
  name: string;
  size: number;
  state:
    | "new"
    | "modified"
    | "unchanged"
    | "failed_previously"
    | "skipped_permanent"
    | "skipped_off"
    | "blocked";
  reason?: string;
  folder_path?: string;
  source_path?: string;
  effective_mode?: string;
  override_scope?: "folder" | "source";
  override_path?: string;
  provider_ancestry?: { id: string; name: string }[];
  structured_group?: StructuredTableGroup;
}

/** Per-category breakdown returned by a preview. */
export interface SyncPreviewCategory {
  new: number;
  modified: number;
  unchanged: number;
  failed_previously: number;
  skipped_permanent: number;
  skipped_off: number;
  blocked: number;
  total_bytes: number;
  bytes_to_process: number;
  estimated_input_tokens: number;
  estimated_embedding_cost_usd: number;
  estimated_extraction_cost_usd: number;
  files: SyncPreviewFile[];
}

/** Per-folder aggregate returned by a file-source sync preview. */
export interface SyncPreviewFolder {
  path: string;
  name: string;
  parent_path: string | null;
  depth: number;
  total_files: number;
  files_to_process: number;
  files_to_skip: number;
  total_bytes: number;
  new: number;
  modified: number;
  unchanged: number;
  failed_previously: number;
  skipped_permanent: number;
  skipped_off: number;
  blocked: number;
  by_category: Record<DataCategory, number>;
  effective_ingest: Record<DataCategory, string>;
  ingest_override: Partial<IngestConfig> | null;
}

export interface SyncPreviewModelInfo {
  provider: string;
  model_id: string;
  display_name: string;
  input_price_per_1m: number | null;
  output_price_per_1m: number | null;
}

export interface FileSyncPreviewResult {
  by_category: Record<DataCategory, SyncPreviewCategory>;
  totals: {
    files_found: number;
    files_to_process: number;
    files_to_skip: number;
    total_bytes_to_process: number;
    estimated_total_cost_usd: number;
    estimated_wallclock_seconds: number;
  };
  models: {
    agent: SyncPreviewModelInfo | null;
    embedding: SyncPreviewModelInfo | null;
  };
  folder_tree?: SyncPreviewFolder[];
  warnings: string[];
  ingest_config: Record<DataCategory, string>;
  ingest_overrides?: IngestOverrides;
  structured_table_groups?: StructuredTableGroup[];
}

export interface ListingSyncPreviewResult {
  status: "listing_source_files";
  files_seen: number;
}

export interface UnavailableSyncPreviewResult {
  status: "no_preview_available";
  reason: string;
  stream_count: number;
  stream_names: string[];
}

export type DatasetPreviewRecordState =
  "new" | "modified" | "unchanged" | "failed_previously" | "skipped_permanent";

export interface OpenAlexPreviewRecord {
  id: string;
  title: string;
  state: DatasetPreviewRecordState;
  publication_year: number;
  publication_date: string;
  cited_by_count: number;
  source_name: string;
  type: string;
  doi: string;
  authors: string;
  institutions: string;
  author_count: number;
  institution_count: number;
  primary_topic: string;
  updated_date: string;
}

export interface DatasetSyncPreviewResult {
  status: "openalex_preview";
  connector_type: "openalex";
  query: {
    query: string;
    from_year: number | null;
    to_year: number | null;
    max_works: number;
    institution_id: string;
    topic_id: string;
    create_tables: boolean;
  };
  totals: {
    new: number;
    modified: number;
    unchanged: number;
    failed_previously: number;
    skipped_permanent: number;
    records_found: number;
    records_to_process: number;
    records_to_skip: number;
    works: number;
    authors: number;
    institutions: number;
    authorships: number;
    coauthorship_edges: number;
    tables_to_create: number;
    networks_to_create: number;
  };
  materializations: { kind: string; name: string }[];
  records: OpenAlexPreviewRecord[];
  warnings: string[];
}

export interface RecordSyncPreviewRecord {
  id: string;
  title: string;
  subtitle: string;
  stream_name: string;
}

export interface RecordSyncPreviewResult {
  status: "record_preview";
  connector_type: string;
  stream_name: string;
  query: Record<string, unknown>;
  totals: {
    records_found: number;
    records_to_process: number;
    records_to_skip: number;
    sample_records: number;
    labels_found?: number;
    context_label?: string;
    context_count?: number;
    context_note?: string;
  };
  records: RecordSyncPreviewRecord[];
  warnings: string[];
}

export type SyncPreviewResult =
  | FileSyncPreviewResult
  | ListingSyncPreviewResult
  | DatasetSyncPreviewResult
  | RecordSyncPreviewResult
  | UnavailableSyncPreviewResult;

/** Shape returned by GET /api/connectors/{id}/preview-sync/{preview_id} */
export interface SyncPreview {
  id: string;
  connector_config_id: string;
  requested_by: string | null;
  status: "pending" | "running" | "complete" | "failed";
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  result: SyncPreviewResult | null;
  created_at: string;
  updated_at: string;
}
