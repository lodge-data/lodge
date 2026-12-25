import { apiFetch } from "@/api/client";

/** Where one step's new outputs land on its next run. */
export interface StepOutputDestination {
  node_key: string;
  /** The folder the step names; null uses the pipeline's destination. */
  output_folder_id: string | null;
  /** The folder new outputs land in now; null is the project root. */
  folder_id: string | null;
  /** That folder's name; null is the project root. */
  folder_name: string | null;
  /** The step uses the pipeline's destination. */
  inherited: boolean;
  /** The named folder is trashed or private, so outputs use the pipeline's. */
  chosen_unavailable: boolean;
}

/** Where a pipeline's outputs land on its next run. */
export interface PipelineOutputDestination {
  /** The folder the pipeline names; null follows the pipeline's own folder. */
  output_folder_id: string | null;
  /** The folder outputs land in now; null is the project root. */
  folder_id: string | null;
  follows_pipeline: boolean;
  /** The named folder is trashed or private, so outputs use the pipeline's folder. */
  chosen_unavailable: boolean;
  /** Every step that creates outputs, with where its new outputs land. */
  steps: StepOutputDestination[];
}

export function getPipelineOutputDestination(definitionId: string) {
  return apiFetch<PipelineOutputDestination>(
    `/admin/pipelines/definitions/${definitionId}/output-destination`,
  );
}
