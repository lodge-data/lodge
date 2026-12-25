import { useEffect, useState } from "react";
import { accessRequest, messageOf, type AccessContext, type Job } from "./api";
import { isInFlight } from "./jobStatus";

export const running = (job: Job | null) => isInFlight(job?.status);

export function useAccessJob(
  context: AccessContext,
  id: string | null,
  refresh = 0,
  base = "/jobs",
) {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    setJob(null);
    setError("");
    if (!id) return;
    const poll = async () => {
      try {
        const next = await accessRequest<Job>(context, `${base}/${id}`);
        if (!live) return;
        setJob(next);
        if (running(next)) timer = setTimeout(() => void poll(), 1000);
      } catch (e) {
        if (live) setError(messageOf(e));
      }
    };
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [context, base, id, refresh]);
  return { job, error };
}
