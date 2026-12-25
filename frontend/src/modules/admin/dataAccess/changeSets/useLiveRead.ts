import { useCallback, useState } from "react";

import { defineSourceText as i18nT } from "@/lib/i18n";
import { messageOf, type AccessContext } from "../api";
import { running, useAccessJob } from "../jobState";
import {
  startWhoSeesWhat,
  type WhoSeesWhatRequest,
  type WhoSeesWhatResult,
} from "./api";

/** Start a read of live access and follow it until it settles. */
export function useLiveRead(context: AccessContext) {
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const { job, error: pollError } = useAccessJob(
    context,
    jobId,
    0,
    "/who-sees-what",
  );
  const start = useCallback(
    async (request: WhoSeesWhatRequest) => {
      setError("");
      setJobId(null);
      try {
        setJobId((await startWhoSeesWhat(context, request)).job_id);
      } catch (cause) {
        setError(messageOf(cause));
      }
    },
    [context],
  );
  const failed =
    job?.status === "failed" ? (job.error ?? i18nT("The check failed.")) : "";
  return {
    start,
    busy: jobId !== null && (job === null || running(job)),
    error: error || pollError || failed,
    result:
      job?.status === "succeeded"
        ? (job.result as WhoSeesWhatResult | undefined)
        : undefined,
  };
}
