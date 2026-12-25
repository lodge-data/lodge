import { apiFetch } from "@/api/client";

export interface CorpusSummary {
  id: string;
  project_id: string;
  project_name: string;
  name: string;
  description: string | null;
  status: string;
  created_at: string;
  updated_at: string;
  profile_count: number;
  run_count: number;
  frontier_urls: number;
  successful_fetches: number;
  failed_fetches: number;
  fetched_host_count: number;
  classifications: number;
  materialized_documents: number;
  materialized_datatables: number;
  available_datatables: number;
  missing_datatable_storage: number;
  queued_urls: number;
  top_host_successful_fetch_share: number;
  latest_run_at: string | null;
}

export interface CountBucket {
  key: string;
  count: number;
}

export interface TopHost {
  host: string;
  count: number;
  average_score: number | null;
}

export interface CampaignProfile {
  id: string;
  name: string;
  vertical: string;
  status: string;
  classifier_key: string;
  classifier_version: string;
  profile_hash: string;
  focus_terms: string[];
  negative_terms: string[];
  label_terms: Record<string, string[]>;
  thresholds: Record<string, unknown>;
  crawl_config: Record<string, unknown>;
  sync_config: Record<string, unknown>;
  updated_at: string;
}

export interface CorpusReport {
  totals: Record<string, number>;
  frontier_status_counts: Record<string, number>;
  fetch_status_counts: Record<string, number>;
  classification_action_counts: Record<string, number>;
  materialized_documents: number;
  materialized_datatables: number;
  fetched_host_count: number;
  top_host_successful_fetch_share: number;
  top_fetched_hosts: Array<{ host: string; successful_fetches: number }>;
  review_metrics: Record<string, unknown>;
  canonical_summary: {
    exact_content_duplicate_clusters?: number;
    exact_content_duplicate_fetches?: number;
    largest_exact_content_cluster?: number;
    title_duplicate_clusters?: number;
    title_duplicate_fetches?: number;
    largest_title_cluster?: number;
    title_sampled_fetches?: number;
    title_sample_limit?: number;
    title_duplicate_cluster_page_class_counts?: Record<string, number>;
    title_duplicate_fetch_page_class_counts?: Record<string, number>;
    top_exact_content_clusters?: DuplicateCluster[];
    top_title_clusters?: DuplicateCluster[];
    top_content_title_clusters?: DuplicateCluster[];
    top_boilerplate_title_clusters?: DuplicateCluster[];
  };
  quality_summary: {
    content_fetches?: number;
    boilerplate_fetches?: number;
    other_fetches?: number;
    content_fetch_share?: number;
    boilerplate_fetch_share?: number;
    exact_duplicate_fetch_share?: number;
    title_duplicate_fetch_share?: number;
    content_title_duplicate_fetches?: number;
    boilerplate_title_duplicate_fetches?: number;
    content_title_duplicate_share?: number;
    boilerplate_title_duplicate_share?: number;
    content_page_classes?: string[];
    boilerplate_page_classes?: string[];
  };
}

export interface DuplicateCluster {
  cluster_key: string;
  size: number;
  unique_url_count: number;
  representative_fetch_id: string;
  representative_url: string | null;
  representative_title: string | null;
  hosts: string[];
  host_count: number;
  source_families: string[];
  source_family_count: number;
  page_class?: string;
  page_class_counts?: Record<string, number>;
  quality_bucket?: string;
  sample_urls: string[];
}

export interface RunRow {
  id: string;
  status: string;
  started_at: string;
  completed_at: string | null;
  fetched_count: number;
  failed_count: number;
  skipped_count: number;
  discovered_count: number;
  queued_count: number;
  max_pages: number;
  max_depth: number | null;
  error_text: string | null;
}

export interface FetchRow {
  id: string;
  status: string;
  status_code: number | null;
  title: string | null;
  requested_url: string;
  final_url: string | null;
  content_type: string | null;
  content_length: number;
  extracted_text_chars: number;
  quality_score: number | null;
  discovered_link_count: number;
  fetched_at: string;
  error_text: string | null;
}

export interface ClassificationRow {
  id: string;
  fetch_id: string;
  title: string | null;
  url: string;
  vertical: string;
  classifier_key: string;
  classifier_version: string;
  action: string;
  confidence: number;
  relevance_score: number;
  document_score: number;
  table_score: number;
  noise_score: number;
  labels: string[];
  reasons: string[];
  classified_at: string;
}

export interface MaterializedDocumentRow {
  mapping_id: string;
  document_id: string | null;
  title: string | null;
  source_url: string;
  quality_score: number | null;
  status: string;
  materialized_at: string | null;
  project_id: string;
}

export interface MaterializedTableRow {
  mapping_id: string;
  datatable_id: string | null;
  display_name: string | null;
  source_url: string;
  row_count: number;
  column_count: number;
  quality_score: number | null;
  status: string;
  storage_status: string;
  storage_error: string | null;
  materialized_at: string | null;
  project_id: string;
}

export interface CorpusDetail {
  summary: CorpusSummary;
  default_crawl_config: Record<string, unknown>;
  profiles: CampaignProfile[];
  report: CorpusReport;
  frontier_status_counts: CountBucket[];
  fetch_status_counts: CountBucket[];
  classification_action_counts: CountBucket[];
  top_queued_hosts: TopHost[];
  recent_runs: RunRow[];
  recent_fetches: FetchRow[];
  recent_classifications: ClassificationRow[];
  materialized_documents: MaterializedDocumentRow[];
  materialized_datatables: MaterializedTableRow[];
}

export async function fetchCorpora(): Promise<CorpusSummary[]> {
  const response = await apiFetch<{ items: CorpusSummary[]; total: number }>(
    "/foundry/web-corpora",
  );
  return response.items;
}

export async function fetchCorpusDetail(id: string): Promise<CorpusDetail> {
  return apiFetch<CorpusDetail>(`/foundry/web-corpora/${id}`);
}
