import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import {
  IconCheck,
  IconFile,
  IconLoader2,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { formatBytes } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { FileUploadError } from "../../../../sdks/typescript/src/file_uploads";
import { uploadFileInChunks } from "@/modules/workspace/chunkedUpload";

import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import type { PromotionTarget } from "@/modules/asset-info/filePromotion";
import {
  plannedFileDestination,
  uploadAndRouteFile,
  type FileUploadOutcome,
} from "@/modules/workspace/fileUploadRouting";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";

interface UploadFilesDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  /** The folder being browsed; uploads land there unless changed. */
  folderId?: string;
  alwaysChunked?: boolean;
  onComplete: (result: { destination: string | null }) => void;
}

type FileStatus = "queued" | "uploading" | "done" | "stored" | "error";

interface QueuedFile {
  key: string;
  file: File;
  status: FileStatus;
  outcome?: FileUploadOutcome;
  error?: string;
  sessionId?: string;
  /** Bytes the server has acknowledged for a chunked upload. */
  sentBytes?: number;
  converting?: boolean;
  phase?: string;
}

function fileKey(file: File): string {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

export function UploadFilesDialog({
  open,
  onOpenChange,
  projectId,
  folderId,
  alwaysChunked = false,
  onComplete,
}: UploadFilesDialogProps) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [queue, setQueue] = useState<QueuedFile[]>([]);
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const activeUpload = useRef<AbortController | null>(null);
  const destination = useCreateDestination(projectId, folderId);

  useEffect(() => () => activeUpload.current?.abort(), []);

  useEffect(() => {
    if (!open) return;
    setStep(0);
    setQueue([]);
    setBusy(false);
    setCancelling(false);
    setDragActive(false);
    setError(null);
  }, [open]);

  const pending = useMemo(
    () =>
      queue.filter(
        (entry) => entry.status === "queued" || entry.status === "error",
      ),
    [queue],
  );
  /** Files this run still has to finish. Counting only ``pending`` would
   *  read "Upload 0 files" for the whole upload, because the file being
   *  sent is neither queued nor failed -- unmissable now that a large
   *  file takes real time to go up. */
  const remaining = useMemo(
    () =>
      busy
        ? queue.filter(
            (entry) =>
              entry.status === "queued" || entry.status === "uploading",
          ).length
        : pending.length,
    [busy, pending.length, queue],
  );

  const addFiles = (files: File[]) => {
    if (files.length === 0) return;
    setQueue((current) => {
      const replacements = new Set(files.map(fileKey));
      return [
        ...current.filter((entry) => !replacements.has(entry.key)),
        ...files.map((file) => ({
          key: fileKey(file),
          file,
          status: "queued" as const,
        })),
      ];
    });
    setError(null);
  };

  const submit = async () => {
    const target = destination.folder;
    if (pending.length === 0 || !target) return;
    setBusy(true);
    setCancelling(false);
    const controller = new AbortController();
    activeUpload.current = controller;
    setError(null);
    const completed: FileUploadOutcome[] = [];
    let uploadFailures = 0;
    let conversionWarnings = 0;

    for (const entry of pending) {
      if (controller.signal.aborted) break;
      setQueue((current) =>
        patchQueuedFile(current, entry.key, {
          status: "uploading",
          error: undefined,
          sentBytes: 0,
          converting: false,
          phase: undefined,
        }),
      );
      try {
        const outcome = await uploadAndRouteFile(projectId, entry.file, {
          ...(alwaysChunked ? { uploadFile: uploadFileInChunks } : {}),
          folderId: target.id,
          resumeSessionId: entry.sessionId,
          signal: controller.signal,
          onProgress: (sentBytes, phase) =>
            setQueue((current) =>
              patchQueuedFile(current, entry.key, { sentBytes, phase }),
            ),
          onConverting: () =>
            setQueue((current) =>
              patchQueuedFile(current, entry.key, { converting: true }),
            ),
        });
        completed.push(outcome);
        if (outcome.conversionError) conversionWarnings += 1;
        setQueue((current) =>
          patchQueuedFile(current, entry.key, {
            status: outcome.conversionError ? "stored" : "done",
            outcome,
            error: outcome.conversionError ?? undefined,
            sentBytes: undefined,
          }),
        );
      } catch (cause) {
        uploadFailures += 1;
        setQueue((current) =>
          patchQueuedFile(current, entry.key, {
            status: "error",
            sessionId:
              cause instanceof FileUploadError ? cause.sessionId : undefined,
            error:
              cause instanceof Error && cause.name === "AbortError"
                ? i18nT("Upload cancelled")
                : cause instanceof Error
                  ? cause.message
                  : i18nT("Upload failed"),
            sentBytes: undefined,
          }),
        );
      }
    }

    setBusy(false);
    setCancelling(false);
    activeUpload.current = null;
    if (completed.length > 0) {
      onComplete({
        destination:
          queue.length === 1 && completed.length === 1
            ? completed[0].destination
            : null,
      });
    }
    if (uploadFailures > 0) {
      setError(
        i18nT(
          "Some files did not upload. Successful files were kept; retry the failed rows.",
        ),
      );
      return;
    }
    if (controller.signal.aborted) {
      setError(i18nT("Upload stopped. Completed files were kept."));
      return;
    }
    if (conversionWarnings > 0) {
      toast.warning(
        i18nT(
          "Upload complete. Files that could not be converted were kept as Files.",
        ),
      );
    } else {
      toast.success(
        completed.some((outcome) => outcome.promotion?.status === "pending")
          ? i18nT("Files saved. Documents are processing in the background.")
          : i18nT("Upload complete"),
      );
    }
    onOpenChange(false);
  };

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={i18nT("Upload files")}
      steps={[i18nT("Choose files"), i18nT("Review destinations")]}
      step={step}
      error={error}
      busy={busy}
      canContinue={
        step === 0
          ? queue.length > 0
          : pending.length > 0 && destination.folder !== null
      }
      onBack={() => setStep(0)}
      onContinue={() => setStep(1)}
      onSubmit={() => void submit()}
      submitLabel={
        remaining === 1
          ? i18nT("Upload 1 file")
          : i18nT("Upload {value0} files", { value0: remaining })
      }
      submitIcon={<IconUpload className="h-4 w-4" />}
      submitTestId="upload-files-submit"
    >
      {step === 0 ? (
        <ChooseFilesStep
          queue={queue}
          busy={busy}
          dragActive={dragActive}
          inputRef={inputRef}
          onAddFiles={addFiles}
          onDragActiveChange={setDragActive}
          onRemove={(key) =>
            setQueue((current) => current.filter((entry) => entry.key !== key))
          }
        />
      ) : (
        <div className="grid gap-3">
          <CreateDestinationField
            projectId={projectId}
            destination={destination}
            disabled={busy}
          />
          <ReviewFilesStep queue={queue} />
        </div>
      )}
      {busy ? (
        <Button
          variant="outline"
          className="mt-3"
          disabled={cancelling}
          onClick={() => {
            setCancelling(true);
            activeUpload.current?.abort();
          }}
        >
          {cancelling ? i18nT("Cancelling upload…") : i18nT("Cancel upload")}
        </Button>
      ) : null}
    </ConfigurationWalkthrough>
  );
}

function ChooseFilesStep({
  queue,
  busy,
  dragActive,
  inputRef,
  onAddFiles,
  onDragActiveChange,
  onRemove,
}: {
  queue: QueuedFile[];
  busy: boolean;
  dragActive: boolean;
  inputRef: RefObject<HTMLInputElement | null>;
  onAddFiles: (files: File[]) => void;
  onDragActiveChange: (active: boolean) => void;
  onRemove: (key: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid gap-3">
      <p className="text-sm text-muted-foreground">
        {i18nT(
          "Documents, spreadsheets, and videos become their governed asset type. Everything else stays available as a File.",
        )}
      </p>
      <button
        type="button"
        onClick={() => inputRef.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          if (!busy) onDragActiveChange(true);
        }}
        onDragLeave={() => onDragActiveChange(false)}
        onDrop={(event) => {
          event.preventDefault();
          onDragActiveChange(false);
          if (!busy) onAddFiles(Array.from(event.dataTransfer.files ?? []));
        }}
        disabled={busy}
        className={`grid min-h-32 place-items-center border border-dashed px-4 py-6 text-center ${
          dragActive
            ? "selection-drop"
            : "border-border bg-muted/10"
        }`}
      >
        <span className="grid gap-1">
          <IconUpload className="mx-auto h-5 w-5 text-muted-foreground" />
          <span className="text-sm font-medium">
            {dragActive ? i18nT("Drop to add") : i18nT("Choose or drop files")}
          </span>
          <span className="text-xs text-muted-foreground">
            {i18nT("Multiple files are supported")}
          </span>
        </span>
      </button>
      <input
        ref={inputRef}
        type="file"
        multiple
        className="sr-only"
        aria-label={i18nT("Choose files")}
        onChange={(event) => {
          onAddFiles(Array.from(event.target.files ?? []));
          event.target.value = "";
        }}
      />
      {queue.length > 0 ? (
        <ul className="max-h-64 divide-y overflow-y-auto border">
          {queue.map((entry) => (
            <li key={entry.key} className="flex items-center gap-2 px-3 py-2">
              <IconFile className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate text-sm">
                {entry.file.name}
              </span>
              <span className="text-xs text-muted-foreground">
                {formatBytes(entry.file.size)}
              </span>
              <button
                type="button"
                onClick={() => onRemove(entry.key)}
                aria-label={i18nT("Remove {value0}", {
                  value0: entry.file.name,
                })}
                className="rounded p-1 text-muted-foreground hover:text-foreground"
              >
                <IconX className="h-3.5 w-3.5" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function ReviewFilesStep({ queue }: { queue: QueuedFile[] }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid gap-3">
      <p className="text-sm text-muted-foreground">
        {i18nT(
          "Lodge keeps the original File and automatically creates the recognized asset shown below.",
        )}
      </p>
      <ul className="max-h-[28rem] divide-y overflow-y-auto border">
        {queue.map((entry) => {
          const planned = plannedFileDestination(entry.file);
          return (
            <li
              key={entry.key}
              className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 px-3 py-2.5"
            >
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium">
                  {entry.file.name}
                </span>
                <span
                  className="block text-xs text-muted-foreground"
                  role={entry.status === "uploading" ? "status" : undefined}
                >
                  {entry.error ??
                    (entry.status === "uploading"
                      ? entry.converting
                        ? i18nT("Creating asset from uploaded file…")
                        : (entry.phase ??
                          (entry.sentBytes === entry.file.size
                            ? i18nT(
                                "Upload received. Checking file safety and saving…",
                              )
                            : i18nT("Uploading {value0} of {value1}…", {
                                value0: formatBytes(entry.sentBytes ?? 0),
                                value1: formatBytes(entry.file.size),
                              })))
                      : i18nT(outcomeDescription(entry.outcome, planned)))}
                </span>
              </span>
              <span className="flex items-center gap-1.5 text-xs font-medium">
                <StatusIcon status={entry.status} />
                {i18nT(destinationLabel(entry.outcome?.target ?? planned))}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function patchQueuedFile(
  queue: QueuedFile[],
  key: string,
  patch: Partial<QueuedFile>,
): QueuedFile[] {
  return queue.map((entry) =>
    entry.key === key ? { ...entry, ...patch } : entry,
  );
}

function destinationLabel(target: PromotionTarget | null): LocalizedText {
  if (target === "document") return defineText("Document");
  if (target === "datatable") return defineText("Data table");
  if (target === "video") return defineText("Video");
  return defineText("File");
}

function outcomeDescription(
  outcome: FileUploadOutcome | undefined,
  planned: PromotionTarget | null,
): LocalizedText {
  if (
    outcome?.promotion?.assets.length &&
    outcome.promotion.assets.length > 1
  ) {
    return defineText("One data table per worksheet");
  }
  if (outcome?.promotion?.status === "pending")
    return defineText("Saved. Document processing in the background.");
  if (outcome) return defineText("Ready");
  if (planned === "document") return defineText("Searchable document");
  if (planned === "datatable") return defineText("Data table per worksheet");
  if (planned === "video") return defineText("Video with playback workspace");
  return defineText("Keep as File");
}

function StatusIcon({ status }: { status: FileStatus }) {
  if (status === "uploading") {
    return <IconLoader2 className="h-3.5 w-3.5 animate-spin" />;
  }
  if (status === "done") {
    return <IconCheck className="h-3.5 w-3.5 text-emerald-600" />;
  }
  if (status === "stored") {
    return <IconFile className="h-3.5 w-3.5 text-amber-600" />;
  }
  if (status === "error") {
    return <IconX className="h-3.5 w-3.5 text-destructive" />;
  }
  return null;
}
