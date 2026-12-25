/** Why a pipeline run or step hides its saved details, in plain language. */

import { defineSourceText } from "@/lib/i18n";

import type { RunContentWithheldReason } from "./managedPipelineRunsApi";

/** The run-level notice. Only a refusal of the reader's own access asks for a rerun. */
export function withheldRunText(
  reason: RunContentWithheldReason | null | undefined,
): string {
  if (reason === "access_refreshing") {
    return defineSourceText(
      "Access to this pipeline's tables is being recalculated. Saved results and error details return when it finishes.",
    );
  }
  return defineSourceText(
    "Saved results are unavailable with your current access. Run this pipeline again for new results.",
  );
}

/** The step-level notice, or null when the step's details are not withheld. */
export function withheldStepText(
  reason: RunContentWithheldReason | null | undefined,
): string | null {
  if (reason === "inputs_not_verified") {
    return defineSourceText(
      "This step's error details are withheld because its inputs were not verified. Run the pipeline again to see full details.",
    );
  }
  if (reason === "access_refreshing") {
    return defineSourceText(
      "This step's details are hidden while access to the pipeline's tables is recalculated. They return when it finishes.",
    );
  }
  if (reason === "inputs_not_readable") {
    return defineSourceText(
      "This step's details are withheld because the run saved content you cannot read.",
    );
  }
  return null;
}

/** A run event line for a step whose details are withheld. */
export function withheldEventText(
  reason: RunContentWithheldReason,
  status: string,
): string {
  if (reason === "access_refreshing") {
    return defineSourceText(
      "{value0} - details hidden while access is recalculated",
      { value0: status },
    );
  }
  if (reason === "inputs_not_readable") {
    return defineSourceText(
      "{value0} - details withheld because the run saved content you cannot read",
      { value0: status },
    );
  }
  return defineSourceText(
    "{value0} - details withheld because the step's inputs were not verified",
    { value0: status },
  );
}
