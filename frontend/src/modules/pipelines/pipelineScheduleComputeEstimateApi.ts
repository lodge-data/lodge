import { apiFetch } from "@/api/client";

/** Why a monthly figure is or is not available. */
export type PipelineScheduleComputeEstimateStatus =
  | "estimated"
  | "not_run_yet"
  | "not_measured"
  | "no_schedule";

/** Monthly compute of a pipeline's schedules, from its recent successful runs. */
export interface PipelineScheduleComputeEstimate {
  status: PipelineScheduleComputeEstimateStatus;
  /** Recent successful runs whose metered compute the estimate averages. */
  runs_measured: number;
  vcpu_hours_per_run: number | null;
  /** Fires in an average month of the enabled cron and interval triggers. */
  scheduled_runs_per_month: number;
  monthly_vcpu_hours: number | null;
  /** The workspace's compute price; null when compute is not billed. */
  usd_per_vcpu_hour: number | null;
  monthly_usd: number | null;
}

export function getPipelineScheduleComputeEstimate(definitionId: string) {
  return apiFetch<PipelineScheduleComputeEstimate>(
    `/admin/pipelines/definitions/${definitionId}/schedule-compute-estimate`,
  );
}
