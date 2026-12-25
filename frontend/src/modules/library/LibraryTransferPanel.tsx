import { useEffect, useState } from "react";
import { IconX } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { usePolledGet } from "@/hooks/usePolledGet";
import { useI18n } from "@/lib/i18n";
import { libraryApi, type TransferJob } from "./api";

export function LibraryTransferPanel({
  projectId,
  job: initial,
  onClose,
  onComplete,
}: {
  projectId: string;
  job: TransferJob;
  onClose: () => void;
  onComplete: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [stopped, setStopped] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const {
    data: polled,
    error: pollError,
    reload,
  } = usePolledGet<TransferJob>(
    `/projects/${projectId}/library/transfers/${initial.id}`,
    stopped ? null : 1000,
  );
  const job = polled ?? initial;
  const terminal =
    job.state === "succeeded" ||
    job.state === "failed" ||
    job.state === "cancelled";
  useEffect(() => {
    if (terminal) {
      setStopped(true);
      onComplete();
    }
  }, [terminal, onComplete]);
  const cancel = async () => {
    setBusy(true);
    setError("");
    try {
      await libraryApi.cancelTransfer(projectId, job.id);
      reload();
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  const download = async () => {
    setBusy(true);
    setError("");
    try {
      const file = await apiFetch<{ url: string; filename: string }>(
        `/projects/${projectId}/library/transfers/${job.id}/download`,
      );
      const link = document.createElement("a");
      link.href = file.url;
      link.download = file.filename;
      link.click();
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  };
  const state =
    job.state === "queued"
      ? i18nT("Queued")
      : job.state === "running"
        ? i18nT("Working")
        : job.state === "succeeded"
          ? i18nT("Complete")
          : job.state === "cancelled"
            ? i18nT("Cancelled")
            : i18nT("Failed");
  return (
    <section
      aria-label={
        job.operation === "copy"
          ? i18nT("Copy progress")
          : i18nT("Download progress")
      }
      data-library-transfers
      className="shrink-0 border-t px-3 py-2 text-xs"
    >
      <div className="flex items-center gap-2">
        <span className="font-medium">
          {job.operation === "copy"
            ? i18nT("Copying items")
            : i18nT("Preparing download")}
        </span>
        <span role="status" className="min-w-0 flex-1 truncate">
          {state} · {job.completed}/{job.total}
          {job.current_label ? ` · ${job.current_label}` : ""}
        </span>
        {!terminal && (
          <Button
            variant="outline"
            size="sm"
            disabled={busy || job.cancel_requested}
            onClick={() => void cancel()}
          >
            {job.cancel_requested ? i18nT("Cancelling") : i18nT("Cancel")}
          </Button>
        )}
        {job.downloadable && (
          <Button size="sm" disabled={busy} onClick={() => void download()}>
            {i18nT("Download")}
          </Button>
        )}
        <IconAction
          size="compact"
          label={i18nT("Close progress")}
          onClick={onClose}
        >
          <IconX size={13} />
        </IconAction>
      </div>
      {!terminal && (
        <progress
          value={job.completed}
          max={Math.max(1, job.total)}
          className="mt-1 h-1 w-full"
        />
      )}
      {job.message && (
        <p className="mt-1 max-h-16 overflow-auto whitespace-pre-wrap">
          {job.message}
        </p>
      )}
      {(error || pollError || job.error) && (
        <p
          role="alert"
          className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap text-destructive"
        >
          {error || pollError || job.error}
        </p>
      )}
    </section>
  );
}
