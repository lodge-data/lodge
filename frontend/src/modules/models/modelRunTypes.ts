import type { EvaluationResult } from "./evaluationTypes";

export type ModelRunKind = "train" | "evaluate" | "batch_predict";
export type ModelRunStatus =
  | "queued"
  | "provisioning"
  | "running"
  | "cancelling"
  | "succeeded"
  | "failed"
  | "cancelled";

export interface ModelRun {
  id: string;
  model_id: string;
  project_id: string;
  run_kind: ModelRunKind;
  status: ModelRunStatus;
  phase: string;
  progress: Record<string, unknown>;
  compute_profile_id: string;
  requested_instances: number;
  max_runtime_seconds: number;
  provider: string;
  provider_job_id: string | null;
  input_bindings: Array<{
    role: "train" | "evaluation" | "prediction" | "context";
    kind?: "datatable" | "video";
    table_id?: string;
    transaction_id?: string;
    video_id?: string;
    display_name?: string;
    row_count?: number | null;
  }>;
  source_model_version_id: string | null;
  output_model_version_id: string | null;
  output_datatable_id: string | null;
  reserved_cost_microusd: number;
  accrued_cost_microusd: number;
  actual_cost_microusd: number | null;
  cost_currency: string;
  cost_reconciliation_status: string;
  admitted_at: string;
  started_at: string | null;
  completed_at: string | null;
  cancel_requested_at: string | null;
  terminal_error_code: string | null;
  terminal_error_message: string | null;
  /** What the run measured: an evaluation's metrics, or a runner-trained version's. */
  result_summary?: {
    metrics?: Record<string, number>;
    evaluation?: EvaluationResult;
  } | null;
  /** Set when the run executed the model's draft source over its version, not the version itself. */
  source_draft_revision?: number | null;
  created_at: string;
  updated_at: string;
}
