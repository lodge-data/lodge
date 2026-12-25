import { useEffect, useRef, useState } from "react";
import { IconRefresh } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { useI18n } from "@/lib/i18n";
import { cleanupJobs, cleanupTerminal, type CleanupJob } from "./cleanupJobs";

export function LibraryCleanupProgress({
  projectId,
  initial,
  onUpdate,
}: {
  projectId: string;
  initial: CleanupJob;
  onUpdate: (job: CleanupJob) => void;
}) {
  const { t: i18nT } = useI18n();
  const [job, setJob] = useState(initial);
  const [error, setError] = useState("");
  const [commandError, setCommandError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const epoch = useRef(0);
  const update = useRef(onUpdate);
  update.current = onUpdate;
  useEffect(() => {
    const current = ++epoch.current;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const next = await cleanupJobs.read(
          projectId,
          initial.id,
          abort.signal,
        );
        if (abort.signal.aborted || epoch.current !== current) return;
        setJob(next);
        setError("");
        update.current(next);
        if (!cleanupTerminal(next.status))
          timer = setTimeout(() => void load(), 1000);
      } catch (cause) {
        if (!abort.signal.aborted && epoch.current === current)
          setError(String(cause));
      }
    };
    void load();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [projectId, initial.id, revision]);
  const command = async (action: "cancel" | "retry") => {
    ++epoch.current;
    setBusy(true);
    setCommandError("");
    try {
      const next = await cleanupJobs.command(projectId, job.id, action);
      setJob(next);
      update.current(next);
    } catch (cause) {
      setCommandError(String(cause));
    } finally {
      setBusy(false);
      setRevision((value) => value + 1);
    }
  };
  const terminal = cleanupTerminal(job.status);
  return (
    <section
      aria-label={i18nT("Storage cleanup progress")}
      className="border-t pt-2 text-xs"
    >
      <div className="flex min-w-0 items-center gap-2">
        <span role="status" className="min-w-0 flex-1 truncate">
          {job.phase}
          {" · "}
          {job.completed}
          {job.total === null ? ` ${i18nT("checked")}` : `/${job.total}`}
        </span>
        {!terminal && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy || job.cancel_requested}
            onClick={() => void command("cancel")}
          >
            {job.cancel_requested ? i18nT("Cancelling") : i18nT("Cancel")}
          </Button>
        )}
        {["failed", "cancelled"].includes(job.status) && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void command("retry")}
          >
            {i18nT("Retry cleanup")}
          </Button>
        )}
        <IconAction
          size="compact"
          label={i18nT("Refresh cleanup")}
          disabled={busy}
          onClick={() => {
            setCommandError("");
            setRevision((value) => value + 1);
          }}
        >
          <IconRefresh size={13} />
        </IconAction>
      </div>
      {!terminal && (
        <progress
          className="mt-1 h-1 w-full"
          value={job.total === null ? undefined : job.completed}
          max={job.total === null ? undefined : Math.max(1, job.total)}
        />
      )}
      {(commandError || error || job.error) && (
        <p
          role="alert"
          className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap text-destructive"
        >
          {commandError || error || job.error}
        </p>
      )}
    </section>
  );
}
