import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { accessRequest, messageOf, type AccessContext } from "../api";
import { running, useAccessJob } from "../jobState";
import { ProgressBar, StatusPill } from "../jobDisplay";
import { keyPath } from "./api";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";

export function MarkingJobProgress({
  context,
  keyId,
  jobId,
  onFinished,
}: {
  context: AccessContext;
  keyId: string;
  jobId: string;
  onFinished?: () => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const base = `${keyPath(keyId)}/jobs`;
  const { job, error } = useAccessJob(context, jobId, refresh, base);
  const notified = useRef("");
  const finished = job && !running(job) ? `${job.id}:${job.status}` : "";
  useEffect(() => {
    if (finished && notified.current !== finished) {
      notified.current = finished;
      onFinished?.();
    }
  }, [finished, onFinished]);
  const control = async (action: string) => {
    setBusy(true);
    setFailure("");
    try {
      await accessRequest(context, `${base}/${jobId}/${action}`, "POST");
      setRefresh((v) => v + 1);
    } catch (e) {
      setFailure(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const labels = {
    running: i18nT("Applying clearance"),
    succeeded: i18nT("Clearance applied"),
  };
  return (
    <div className="flex flex-col gap-1.5" aria-live="polite">
      <div className="flex items-center gap-2">
        {job ? (
          <StatusPill status={job.status} labels={labels} />
        ) : (
          <Pill>{i18nT("Loading progress…")}</Pill>
        )}
        {job?.processed ? (
          <span className="text-caption text-muted-foreground tabular-nums">
            {job.total
              ? i18nT("{processed} of {total}", {
                  processed: job.processed,
                  total: job.total,
                })
              : job.processed}
          </span>
        ) : null}
        <div className="flex-1" />
        {job && running(job) && job.status !== "cancelling" && (
          <Button
            size="sm"
            variant="ghost"
            className="h-6 px-2 text-xs"
            disabled={busy}
            onClick={() => void control("cancel")}
          >
            {i18nT("Cancel")}
          </Button>
        )}
        {job && ["cancelled", "failed"].includes(job.status) && (
          <Button
            size="sm"
            variant="outline"
            className="h-6 px-2 text-xs"
            disabled={busy}
            onClick={() => void control("retry")}
          >
            {i18nT("Retry")}
          </Button>
        )}
      </div>
      {job && (
        <ProgressBar
          processed={job.processed}
          total={job.total}
          status={job.status}
        />
      )}
      <ErrorNote>{error || failure || job?.error}</ErrorNote>
    </div>
  );
}
