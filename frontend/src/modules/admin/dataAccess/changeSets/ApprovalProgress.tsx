import { defineSourceText as i18nT } from "@/lib/i18n";
import { ProgressBar } from "../jobDisplay";
import type { ApplyingJob } from "./api";
import { applyingSentence, progressSentence } from "./sentences";

/** The work an approval started, each with real progress and the time left. */
export function ApprovalProgress({
  jobs,
  now,
}: {
  jobs: ApplyingJob[];
  now: number;
}) {
  // Once every part is in place the Applied status says so; finished bars are noise.
  if (jobs.every((job) => job.status === "succeeded")) return null;
  return (
    <div className="flex flex-col gap-1.5" data-testid="approval-progress">
      <h4 className="text-xs font-medium text-muted-foreground">
        {i18nT("Putting the change in place")}
      </h4>
      <ul className="flex flex-col gap-2">
        {jobs.map((job) => (
          <li key={job.job_id} className="flex min-w-0 flex-col gap-1">
            <span className="break-words text-sm">{applyingSentence(job)}</span>
            <ProgressBar
              processed={job.processed}
              total={job.total}
              status={job.status}
            />
            <span className="break-words text-xs text-muted-foreground">
              {progressSentence(job, now)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
