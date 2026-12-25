import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { jobActive, type BenchmarkJob } from "./benchmarkJobs";
import type { SavedBenchmark } from "./benchmarkTypes";
import { formatWhen } from "./jobStatus";
import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

export function BenchmarkApproval({
  benchmark,
  jobs,
  total,
  offset,
  onOffset,
  canCancel,
  busy,
  onCancel,
}: {
  benchmark: SavedBenchmark;
  jobs: BenchmarkJob[];
  total: number;
  offset: number;
  onOffset: (offset: number) => void;
  canCancel: boolean;
  busy: boolean;
  onCancel: (job: BenchmarkJob) => void;
}) {
  const summary = benchmark.revoked_at
    ? i18nT("Withdrawn on {date}. Nothing new is released.", {
        date: formatWhen(benchmark.revoked_at),
      })
    : benchmark.approved_at
      ? i18nT("Approved on {date} by {who}.", {
          date: formatWhen(benchmark.approved_at),
          who: benchmark.approved_by ?? i18nT("an approver"),
        })
      : i18nT(
          "Waiting for an approver. Saving changes creates a new version that needs approval again.",
        );
  return (
    <Section
      title={i18nT("Approval")}
      description={i18nT("Version {version}. {summary}", {
        version: benchmark.current_version,
        summary,
      })}
      flush
    >
      {jobs.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("No approvals or releases have run yet.")}
        </p>
      ) : (
        <table className={dataTable.root}>
          <thead className={dataTable.head}>
            <tr>
              <th className={dataTable.th}>{i18nT("Step")}</th>
              <th className={dataTable.th}>{i18nT("Status")}</th>
              <th className={dataTable.th}>{i18nT("Progress")}</th>
              <th className={`${dataTable.th} w-24`}>
                <span className="sr-only">{i18nT("Actions")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((job) => (
              <tr key={job.id} className={dataTable.row}>
                <td className={dataTable.td}>
                  <div>
                    {job.kind === "approve"
                      ? i18nT("Approval")
                      : i18nT("Release")}
                  </div>
                  <div className="text-caption text-muted-foreground">
                    {formatWhen(job.created_at)}
                  </div>
                </td>
                <td className={dataTable.td}>
                  <Pill
                    tone={
                      job.error_text
                        ? "danger"
                        : jobActive(job)
                          ? "accent"
                          : "neutral"
                    }
                  >
                    {job.status}
                  </Pill>
                  {job.error_text && (
                    <div className="mt-1.5">
                      <ErrorNote>{job.error_text}</ErrorNote>
                    </div>
                  )}
                </td>
                <td className={`${dataTable.td} text-muted-foreground`}>
                  {job.phase} {job.progress}%
                </td>
                <td className={`${dataTable.td} text-right`}>
                  {canCancel && jobActive(job) && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      disabled={busy || !!job.cancel_requested_at}
                      onClick={() => onCancel(job)}
                    >
                      {job.cancel_requested_at
                        ? i18nT("Cancelling")
                        : i18nT("Cancel")}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {total > 25 && (
        <div className="flex items-center gap-2 border-t bg-muted/30 px-3 py-2 text-xs">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={offset === 0}
            onClick={() => onOffset(Math.max(0, offset - 25))}
          >
            {i18nT("Previous")}
          </Button>
          <span className="text-muted-foreground">
            {i18nT("{from} to {to} of {total}", {
              from: offset + 1,
              to: Math.min(total, offset + 25),
              total,
            })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={offset + 25 >= total}
            onClick={() => onOffset(offset + 25)}
          >
            {i18nT("Next")}
          </Button>
        </div>
      )}
    </Section>
  );
}
