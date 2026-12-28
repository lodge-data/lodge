import { useEffect, useState } from "react";
import { IconActivity } from "@tabler/icons-react";
import { IconAction } from "@/components/ui/icon-action";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import type { PillTone } from "@/components/ui/pill-tones";
import { ErrorNote } from "@/components/ui/section";
import { TabStrip } from "@/components/ui/tab-strip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { libraryApi, type TransferJob } from "./api";
import { cleanupJobs, type CleanupJob } from "./cleanupJobs";
import { LibraryCleanupProgress } from "./LibraryCleanupProgress";
import { RunHealthPanel } from "./RunHealthPanel";
import {
  activeAttentionCount,
  attentionTitle,
  useRunAttention,
} from "./runAttention";
import { RunTime } from "./RunHealthRow";
import { statusLabel, statusTone } from "./runHealthText";

type Job = TransferJob | CleanupJob;
type View = "health" | "transfers" | "cleanup";

function jobStatus(
  job: Job,
  i18nT: ReturnType<typeof useI18n>["t"],
): { label: string; tone: PillTone } {
  if ("phase" in job) return { label: job.phase, tone: "neutral" };
  return { label: statusLabel(job.state, i18nT), tone: statusTone(job.state) };
}

export function LibraryJobsButton({
  projectId,
  onSelect,
  canCleanup,
}: {
  projectId: string;
  onSelect: (job: TransferJob) => void;
  canCleanup: boolean;
}) {
  const { t: i18nT, formatCompactNumber, formatNumber } = useI18n();
  const attention = useRunAttention(projectId);
  const failing = activeAttentionCount(attention.data);
  const label = failing
    ? attentionTitle(failing, i18nT)
    : i18nT("Running tasks");
  const [open, setOpen] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [kind, setKind] = useState<View>("health");
  const view = !canCleanup && kind === "cleanup" ? "health" : kind;
  const [selectedCleanup, setSelectedCleanup] = useState<CleanupJob | null>(
    null,
  );
  const [offset, setOffset] = useState(0);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!open || view === "health") return;
    const abort = new AbortController();
    setLoading(true);
    setError("");
    if (offset === 0) setJobs([]);
    const request =
      view === "cleanup"
        ? cleanupJobs.list(projectId, offset, abort.signal).then((page) => ({
            jobs: page.jobs,
            more: offset + page.jobs.length < page.total,
          }))
        : libraryApi
            .transfers(projectId, offset, abort.signal)
            .then((page) => ({ jobs: page, more: page.length === 50 }));
    void request
      .then((page) => {
        if (abort.signal.aborted) return;
        setJobs((previous) =>
          offset === 0 ? page.jobs : [...previous, ...page.jobs],
        );
        setMore(page.more);
      })
      .catch((cause) => {
        if (!abort.signal.aborted) setError(String(cause));
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [open, offset, projectId, revision, view]);
  return (
    <>
      <IconAction
        label={label}
        className="relative"
        onClick={() => {
          setOffset(0);
          if (failing) setKind("health");
          setOpen(true);
        }}
      >
        <IconActivity size={20} />
        {failing > 0 && (
          <span
            aria-hidden
            data-testid="run-attention-badge"
            className="absolute -right-0.5 -top-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-destructive px-1 text-caption font-semibold leading-none text-white"
          >
            {formatCompactNumber(failing)}
          </span>
        )}
      </IconAction>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex h-[min(85dvh,40rem)] max-w-2xl flex-col gap-3 overflow-hidden p-4">
          <DialogHeader className="shrink-0">
            <DialogTitle>{i18nT("Running tasks")}</DialogTitle>
          </DialogHeader>
          <TabStrip<View>
            label={i18nT("Job type")}
            className="shrink-0 border-b border-border/60"
            value={view}
            onChange={(next) => {
              setKind(next);
              setOffset(0);
              setSelectedCleanup(null);
            }}
            tabs={[
              {
                id: "health",
                label: (
                  <span className="inline-flex items-center gap-1.5">
                    {i18nT("Run health")}
                    {failing > 0 && (
                      <Pill tone="danger">{formatCompactNumber(failing)}</Pill>
                    )}
                  </span>
                ),
              },
              { id: "transfers", label: i18nT("Copies and downloads") },
              ...(canCleanup
                ? [{ id: "cleanup" as const, label: i18nT("Storage cleanup") }]
                : []),
            ]}
          />
          {view === "health" ? (
            <div className="min-h-0 flex-1 overflow-y-auto">
              <RunHealthPanel projectId={projectId} attention={attention} />
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col gap-3">
              <div className="min-h-0 flex-1 overflow-auto rounded-xl border">
                <table className={cn(dataTable.root, "table-fixed")}>
                  <thead className={dataTable.head}>
                    <tr>
                      <th className={cn(dataTable.th, "w-40")}>
                        {i18nT("Action")}
                      </th>
                      <th className={dataTable.th}>{i18nT("Status")}</th>
                      <th className={cn(dataTable.th, "w-32")}>
                        {i18nT("Started")}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.map((job) => {
                      const status = jobStatus(job, i18nT);
                      return (
                        <tr key={job.id} className={dataTable.row}>
                          <td className={dataTable.td}>
                            <Button
                              type="button"
                              size="xs"
                              variant="outline"
                              onClick={() => {
                                if ("operation" in job) {
                                  onSelect(job);
                                  setOpen(false);
                                } else setSelectedCleanup(job);
                              }}
                            >
                              {"operation" in job
                                ? job.operation === "copy"
                                  ? i18nT("Copy")
                                  : i18nT("Download")
                                : i18nT("Storage cleanup")}
                            </Button>
                          </td>
                          <td className={dataTable.td}>
                            <span className="flex flex-wrap items-center gap-2">
                              <Pill tone={status.tone}>{status.label}</Pill>
                              <span className="text-label text-muted-foreground">
                                {job.total === null
                                  ? `${formatNumber(job.completed)} ${i18nT("checked")}`
                                  : `${formatNumber(job.completed)}/${formatNumber(job.total)}`}
                              </span>
                            </span>
                          </td>
                          <td className={dataTable.td}>
                            <RunTime value={job.created_at} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {!jobs.length && !loading && !error && (
                  <p className="px-4 py-3 text-label text-muted-foreground">
                    {i18nT("No jobs")}
                  </p>
                )}
              </div>
              {view === "cleanup" && selectedCleanup && (
                <LibraryCleanupProgress
                  key={selectedCleanup.id}
                  projectId={projectId}
                  initial={selectedCleanup}
                  onUpdate={(next) =>
                    setJobs((previous) =>
                      previous.map((job) => (job.id === next.id ? next : job)),
                    )
                  }
                />
              )}
              <ErrorNote>{error}</ErrorNote>
              <div className="flex justify-end gap-2">
                {error && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setRevision((value) => value + 1)}
                  >
                    {i18nT("Retry")}
                  </Button>
                )}
                {loading && (
                  <span
                    role="status"
                    className="self-center text-label text-muted-foreground"
                  >
                    {i18nT("Loading")}
                  </span>
                )}
                {more && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={loading}
                    onClick={() => setOffset(jobs.length)}
                  >
                    {i18nT("Load more")}
                  </Button>
                )}
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
