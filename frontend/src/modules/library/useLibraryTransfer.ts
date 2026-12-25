import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { libraryApi, type TransferJob } from "./api";

/** Keep history, drag, keyboard and reload on the same durable job URL. */
export function useLibraryTransfer(projectId: string) {
  const [params, setParams] = useSearchParams();
  const id = params.get("transfer");
  const [stored, setStored] = useState<{
    projectId: string;
    job: TransferJob;
  } | null>(null);
  const transfer =
    stored?.projectId === projectId && stored.job.id === id ? stored.job : null;
  const showTransfer = useCallback(
    (job: TransferJob) => {
      setStored({ projectId, job });
      setParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          next.set("transfer", job.id);
          return next;
        },
        { replace: true },
      );
    },
    [projectId, setParams],
  );
  const closeTransfer = useCallback(() => {
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete("transfer");
        return next;
      },
      { replace: true },
    );
  }, [setParams]);
  useEffect(() => {
    if (!id) {
      return;
    }
    if (transfer?.id === id) return;
    const abort = new AbortController();
    setStored(null);
    void libraryApi.transfer(projectId, id, abort.signal).then(
      (job) => {
        if (!abort.signal.aborted) setStored({ projectId, job });
      },
      (error) => {
        if (!abort.signal.aborted) toast.error(String(error));
      },
    );
    return () => abort.abort();
  }, [projectId, id, transfer?.id]);
  return { transfer, showTransfer, closeTransfer };
}
