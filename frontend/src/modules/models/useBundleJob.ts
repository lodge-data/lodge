import { useCallback, useState } from "react";
import { toast } from "sonner";

import { useI18n } from "@/lib/i18n";

import { bundleJobPercent, cancelBundleJob, type ModelBundleJob } from "./bundleJobs";

const ENDED: ReadonlySet<ModelBundleJob["status"]> = new Set([
  "succeeded",
  "failed",
  "cancelled",
]);

/** The bundle job a component is waiting on: its progress, and a way to stop it. */
export function useBundleJob() {
  const { t } = useI18n();
  const [job, setJob] = useState<ModelBundleJob | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const track = useCallback((next: ModelBundleJob) => setJob(next), []);
  const reset = useCallback(() => {
    setJob(null);
    setCancelling(false);
  }, []);
  /** Ask the server to stop the job; the wait then ends with a cancellation error. */
  const cancel = useCallback(async () => {
    if (!job) return;
    setCancelling(true);
    try {
      await cancelBundleJob(job);
    } catch (error) {
      setCancelling(false);
      throw error;
    }
  }, [job]);
  /** Cancel from a Stop button: a refusal is shown as a toast instead of thrown. */
  const stop = useCallback(() => {
    void cancel().catch((reason: unknown) =>
      toast.error(reason instanceof Error ? reason.message : t("The job could not be stopped")),
    );
  }, [cancel, t]);

  return {
    job,
    percent: job ? bundleJobPercent(job) : null,
    /** A job is queued or running, so it can still be cancelled. */
    active: job !== null && !ENDED.has(job.status) && !job.cancel_requested,
    cancelling,
    track,
    reset,
    cancel,
    stop,
  };
}
