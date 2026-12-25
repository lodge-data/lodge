import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import type { ProjectSetupState } from "./api";
import { doneCount } from "./setupModel";

/** One compact line on project home until setup is complete. */
export function FinishSetupLine({
  projectId,
  setup,
}: {
  projectId: string;
  setup: ProjectSetupState;
}) {
  const { t: i18nT } = useI18n();
  if (setup.complete && setup.pending_input_requests === 0) return null;
  return (
    <div
      data-testid="finish-setup-line"
      className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 rounded-xl bg-surface-raised px-4 py-2.5 text-body"
    >
      <span className="text-muted-foreground">
        {setup.complete
          ? i18nT("Setup checklist complete")
          : i18nT("Setup: {value0} of {value1} steps done", {
              value0: doneCount(setup.steps),
              value1: setup.steps.length,
            })}
        {setup.pending_input_requests > 0
          ? ` · ${i18nT("{value0} waiting on you", { value0: setup.pending_input_requests })}`
          : ""}
      </span>
      <Link
        to={`/projects/${projectId}/setup`}
        className="font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {setup.complete ? i18nT("Review questions") : i18nT("Finish setup")}
      </Link>
    </div>
  );
}
