import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { Job } from "@/modules/admin/dataAccess/api";
import { running } from "@/modules/admin/dataAccess/jobState";

export function SharingProgress({
  base,
  jobId,
}: {
  base: string;
  jobId: string;
}) {
  const { t: i18nT } = useI18n();
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const next = await apiFetch<Job>(`${base}/jobs/${jobId}`);
        if (!live) return;
        setJob(next);
        setError("");
        if (running(next)) timer = setTimeout(() => void poll(), 1000);
      } catch (e) {
        if (live)
          setError(
            e instanceof Error
              ? e.message
              : i18nT("Unable to load sharing progress"),
          );
      }
    };
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [base, jobId, refresh, i18nT]);
  const control = async (action: "cancel" | "retry") => {
    setBusy(true);
    try {
      await apiFetch(`${base}/jobs/${jobId}/${action}`, { method: "POST" });
      setRefresh((v) => v + 1);
    } catch (e) {
      setError(
        e instanceof Error ? e.message : i18nT("Unable to update sharing job"),
      );
    } finally {
      setBusy(false);
    }
  };
  const status = job
    ? {
        queued: i18nT("Queued"),
        running: i18nT("Updating sharing"),
        cancelling: i18nT("Cancelling"),
        cancelled: i18nT("Cancelled"),
        succeeded: i18nT("Sharing updated"),
        failed: i18nT("Failed"),
      }[job.status]
    : i18nT("Loading progress…");
  return (
    <div className="space-y-1 border-t pt-2 text-xs" aria-live="polite">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1">
          {status}
          {job && job.processed > 0 ? ` · ${job.processed}` : ""}
        </span>
        {job && running(job) && job.status !== "cancelling" && (
          <Button
            size="xs"
            variant="outline"
            disabled={busy}
            onClick={() => void control("cancel")}
          >
            {i18nT("Cancel")}
          </Button>
        )}
        {job && ["failed", "cancelled"].includes(job.status) && (
          <Button
            size="xs"
            variant="outline"
            disabled={busy}
            onClick={() => void control("retry")}
          >
            {i18nT("Retry")}
          </Button>
        )}
      </div>
      {(error || job?.error) && (
        <p role="alert" className="text-destructive">
          {error || job?.error}
        </p>
      )}
    </div>
  );
}
