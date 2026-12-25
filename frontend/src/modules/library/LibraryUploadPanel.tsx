import { useEffect, useRef, useState } from "react";
import { IconX } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import {
  uploadAndRouteFile,
  type FileUploadOutcome,
} from "@/modules/workspace/fileUploadRouting";
import { useI18n } from "@/lib/i18n";
import { libraryApi, resolveLibraryFolder } from "./api";
import type { UploadEntry, UploadPlan } from "./directoryUpload";

interface UploadStatus {
  completed: number;
  bytes: number;
  current: string;
  state: "running" | "done" | "cancelled";
  failures: { entry: UploadEntry; message: string }[];
}
export function LibraryUploadPanel({
  projectId,
  folderId,
  plan,
  onComplete,
  onClose,
}: {
  projectId: string;
  folderId: string;
  plan: UploadPlan;
  onComplete: () => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [status, setStatus] = useState<UploadStatus>({
    completed: 0,
    bytes: 0,
    current: "",
    state: "running",
    failures: [],
  });
  const [retry, setRetry] = useState(0);
  const pending = useRef(plan.files);
  const controller = useRef<AbortController | null>(null);
  const folderMap = useRef<Record<string, string>>({});
  const completed = useRef(new Set<string>());
  const [conversions, setConversions] = useState<FileUploadOutcome[]>([]);
  useEffect(() => {
    const abort = new AbortController();
    controller.current = abort;
    setStatus({
      completed: completed.current.size,
      bytes: 0,
      current: i18nT("Preparing folders"),
      state: "running",
      failures: [],
    });
    const run = async () => {
      await Promise.resolve();
      if (abort.signal.aborted) return;
      const failures: UploadStatus["failures"] = [];
      let bytes = 0;
      try {
        const parent = await resolveLibraryFolder(
          projectId,
          folderId,
          abort.signal,
        );
        const missing = plan.directories.filter(
          (path) => !folderMap.current[path],
        );
        // Keep requests bounded without losing directories beyond the API batch limit.
        for (let index = 0; index < missing.length; index += 20000) {
          abort.signal.throwIfAborted();
          const result = await libraryApi.createFolderPaths(
            projectId,
            parent,
            missing.slice(index, index + 20000),
            abort.signal,
          );
          Object.assign(folderMap.current, result.folders);
        }
        for (const entry of pending.current) {
          abort.signal.throwIfAborted();
          if (completed.current.has(entry.key)) continue;
          const slash = entry.path.lastIndexOf("/");
          const destination =
            slash < 0 ? parent : folderMap.current[entry.path.slice(0, slash)];
          if (!destination)
            throw new Error(i18nT("The destination folder is unavailable"));
          setStatus((previous) => ({ ...previous, current: entry.path }));
          try {
            const outcome = await uploadAndRouteFile(projectId, entry.file, {
              folderId: destination,
              signal: abort.signal,
              onProgress: (sent) =>
                setStatus((previous) => ({ ...previous, bytes: bytes + sent })),
              onConverting: () =>
                setStatus((previous) => ({
                  ...previous,
                  current: `${entry.path} · ${i18nT("Converting")}`,
                })),
            });
            completed.current.add(entry.key);
            if (outcome.conversionError)
              setConversions((previous) => [...previous, outcome]);
          } catch (error) {
            abort.signal.throwIfAborted();
            failures.push({ entry, message: String(error) });
          }
          bytes += entry.file.size;
          setStatus((previous) => ({
            ...previous,
            completed: completed.current.size,
            bytes,
            failures: [...failures],
          }));
          onComplete();
        }
        setStatus((previous) => ({
          ...previous,
          current: "",
          state: "done",
          failures,
        }));
      } catch (error) {
        if (abort.signal.aborted)
          setStatus((previous) => ({ ...previous, state: "cancelled" }));
        else
          setStatus((previous) => ({
            ...previous,
            state: "done",
            failures: [
              ...previous.failures,
              ...pending.current
                .filter((entry) => !completed.current.has(entry.key))
                .map((entry) => ({ entry, message: String(error) })),
            ],
          }));
      } finally {
        onComplete();
      }
    };
    void run();
    return () => abort.abort();
    // The plan and completion callback are stable for this keyed upload batch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, folderId, plan, retry]);
  const remaining = plan.files.filter(
    (entry) => !completed.current.has(entry.key),
  );
  return (
    <section
      data-library-upload
      aria-label={i18nT("Upload progress")}
      className="shrink-0 border-t px-3 py-2 text-xs"
    >
      <div className="flex items-center gap-2">
        <span role="status" className="min-w-0 flex-1 truncate">
          {status.state === "running"
            ? i18nT("Uploading")
            : status.state === "cancelled"
              ? i18nT("Cancelled")
              : i18nT("Upload complete")}{" "}
          · {status.completed}/{plan.files.length}
          {status.current ? ` · ${status.current}` : ""}
        </span>
        {status.state === "running" ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => controller.current?.abort()}
          >
            {i18nT("Cancel")}
          </Button>
        ) : (
          remaining.length > 0 && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                pending.current = remaining;
                setRetry((value) => value + 1);
              }}
            >
              {i18nT("Retry remaining")}
            </Button>
          )
        )}
        {status.state !== "running" && (
          <IconAction
            size="compact"
            label={i18nT("Close uploads")}
            onClick={onClose}
          >
            <IconX size={13} />
          </IconAction>
        )}
      </div>
      {status.state === "running" && (
        <progress
          className="mt-1 h-1 w-full"
          value={status.bytes}
          max={Math.max(
            1,
            plan.files.reduce((sum, entry) => sum + entry.file.size, 0),
          )}
        />
      )}
      {(status.failures.length > 0 || conversions.length > 0) && (
        <div
          role="alert"
          className="mt-1 max-h-28 overflow-auto whitespace-pre-wrap text-destructive"
        >
          {status.failures.map((failure, index) => (
            <p key={`${failure.entry.path}:${index}`}>
              {failure.entry.path}: {failure.message}
            </p>
          ))}
          {conversions.map((outcome, index) => (
            <p key={index}>
              {outcome.file.filename}: {outcome.conversionError}{" "}
              <a href={outcome.destination} className="underline">
                {i18nT("Open original file")}
              </a>
            </p>
          ))}
        </div>
      )}
    </section>
  );
}
