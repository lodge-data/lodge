import { isInFlight } from "./jobStatus";

export interface BenchmarkJob {
  id: string;
  kind: "approve" | "release";
  status: string;
  phase: string;
  progress: number;
  error_text: string | null;
  created_at: string;
  finished_at: string | null;
  cancel_requested_at: string | null;
}
export const jobActive = (job: BenchmarkJob) => isInFlight(job.status);
