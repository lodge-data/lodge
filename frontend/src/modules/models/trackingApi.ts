import { apiFetch } from "@/api/client";
import type { ModelRun } from "./api";

export type DatasetRole = "train" | "evaluation" | "context";

export interface MetricSeriesPoint {
  step: number;
  value: number;
  logged_at: string;
}

export interface MetricSeries {
  name: string;
  points: MetricSeriesPoint[];
}

export interface RunTracking {
  run: ModelRun;
  parameters: Record<string, unknown>;
  summary_metrics: Record<string, unknown>;
  series: MetricSeries[];
}

export interface DatasetLink {
  id: string;
  table_id: string;
  role: DatasetRole;
  created_at: string;
}

export interface DatasetUse {
  run_id: string;
  run_kind: string;
  run_status: string;
  role: string;
  transaction_id: string;
  row_count: number | null;
  model_version_id: string | null;
  created_at: string;
}

export interface ModelDataset {
  table_id: string;
  display_name: string;
  row_count: number;
  declared: DatasetLink[];
  uses: DatasetUse[];
}

export interface ModelOutput {
  table_id: string;
  display_name: string;
  row_count: number;
  run_id: string;
  run_kind: string;
  model_version_id: string | null;
  created_at: string;
}

export interface ModelDatasets {
  datasets: ModelDataset[];
  outputs: ModelOutput[];
}

/** The most runs one comparison holds; each gets its own fixed chart color. */
export const MAX_COMPARED_RUNS = 8;

export function fetchRunTracking(
  modelId: string,
  runIds: string[],
): Promise<{ runs: RunTracking[] }> {
  const query = runIds.map((id) => `run_ids=${encodeURIComponent(id)}`).join("&");
  return apiFetch(`/models/${modelId}/run-tracking?${query}`);
}

export function fetchModelDatasets(modelId: string): Promise<ModelDatasets> {
  return apiFetch(`/models/${modelId}/datasets`);
}

export function declareModelDataset(
  modelId: string,
  tableId: string,
  role: DatasetRole,
): Promise<DatasetLink> {
  return apiFetch(`/models/${modelId}/datasets`, {
    method: "POST",
    body: JSON.stringify({ table_id: tableId, role }),
  });
}

export function removeModelDataset(modelId: string, linkId: string): Promise<void> {
  return apiFetch(`/models/${modelId}/datasets/${linkId}`, { method: "DELETE" });
}
