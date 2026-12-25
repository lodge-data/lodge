import type { AssetKind } from "@/modules/workspace/api";

export interface AssetHealthSummaryRow {
  project_id: string;
  project_name: string | null;
  kind: AssetKind;
  total: number;
  empty: number;
  isolated: number;
  source: number;
  terminal: number;
  intermediate: number;
  unknown: number;
}

export interface AssetHealthSummaryResponse {
  rows: AssetHealthSummaryRow[];
}

export interface AssetHealthExceptionAssetRow {
  project_id: string;
  project_name: string | null;
  kind: AssetKind;
  asset_id: string;
  asset_name: string | null;
  status: "empty" | "isolated" | "unknown";
  computed_at: string | null;
  updated_at: string;
  detail_url: string;
}

export interface AssetHealthExceptionAssetsResponse {
  rows: AssetHealthExceptionAssetRow[];
}

export interface AssetHealthComputeRun {
  id: string;
  source: string;
  status: "queued" | "planning" | "running" | "success" | "failure" | "cancelled";
  requested_by: string | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
  total_batches: number;
  queued_batches: number;
  running_batches: number;
  succeeded_batches: number;
  failed_batches: number;
  total_assets: number;
  processed_assets: number;
  failed_assets: number;
  progress_message: string | null;
  error_text: string | null;
}

export interface AssetHealthRunResponse {
  run: AssetHealthComputeRun | null;
}
