import {
  approveOperationRun,
  cancelOperationRun,
  executeOperationRun,
  requestOperationRunRevision,
  updateOperationRunParameters,
  updateOperationRunTargetProperties,
} from "@/modules/approvals/api";
import type { ReviewApi } from "@/modules/approvals/operationReview";
import { warnNotApplied } from "@/modules/operations/notAppliedToast";

/** The requests a review card makes. Approving an agent's held output writes
 * its values, so both approving and running can finish a run. */
export const REVIEW_API: ReviewApi = {
  updateParameters: updateOperationRunParameters,
  updateTargetProperties: updateOperationRunTargetProperties,
  approve: async (runId, expectedVersion) =>
    warnNotApplied(await approveOperationRun(runId, expectedVersion)),
  execute: async (runId) => warnNotApplied(await executeOperationRun(runId)),
  reject: cancelOperationRun,
  requestRevision: requestOperationRunRevision,
};
