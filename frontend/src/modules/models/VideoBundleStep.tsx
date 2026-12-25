import { Button } from "@/components/ui/button";
import { formatBytes } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

import { bundleJobPercent } from "./bundleJobs";
import { BUNDLE_ACCEPT, type BundleProgress } from "./videoModelApi";

/** Choose the code bundle of a model trained outside Lodge. */
export function VideoBundleStep({
  file,
  onFile,
}: {
  file: File | null;
  onFile: (file: File | null) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid gap-5">
      <div>
        <h3 className="text-base font-semibold">{i18nT("Upload the model")}</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {i18nT(
            "Choose the .tar.gz or .zip file with your model's code and weights. It must include lodge-model.json, which says how to start the model.",
          )}
        </p>
      </div>
      <label className="grid gap-1 text-xs font-medium">
        {i18nT("Model file")}
        <input
          type="file"
          accept={BUNDLE_ACCEPT}
          data-testid="create-bundle-input"
          className="text-sm"
          onChange={(event) => onFile(event.target.files?.[0] ?? null)}
        />
      </label>
      {file ? (
        <p className="text-xs text-muted-foreground">
          {file.name} · {formatBytes(file.size)}
        </p>
      ) : null}
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "The upload becomes version 1. Nobody can run it until someone allowed to release models approves it.",
        )}
      </p>
    </div>
  );
}

/**
 * Where an upload stands. Checking and storing a large bundle runs as a job that can take
 * minutes; ``onCancel`` stops it while it is still running.
 */
export function BundleProgressStatus({
  progress,
  onCancel,
  cancelling = false,
}: {
  progress: BundleProgress;
  onCancel?: () => void;
  cancelling?: boolean;
}) {
  const { t: i18nT } = useI18n();
  if (progress.stage === "upload") {
    return (
      <span data-testid="bundle-upload-progress">
        {i18nT("Uploading the bundle… {value0}%", { value0: progress.percent })}
      </span>
    );
  }
  const { job } = progress;
  const running = job.status === "queued" || job.status === "running" || job.status === "stalled";
  return (
    <span className="inline-flex items-center gap-2" data-testid="bundle-upload-progress">
      <span>
        {job.status === "queued"
          ? i18nT("Waiting to check the bundle…")
          : i18nT("Checking and storing the bundle… {value0}%", {
              value0: bundleJobPercent(job),
            })}
      </span>
      {onCancel && running ? (
        <Button
          size="sm"
          variant="ghost"
          className="h-6 px-2"
          disabled={cancelling || job.cancel_requested}
          onClick={onCancel}
          data-testid="bundle-job-cancel"
        >
          {cancelling || job.cancel_requested ? i18nT("Stopping…") : i18nT("Stop")}
        </Button>
      ) : null}
    </span>
  );
}

export function VideoBundleReview({
  name,
  file,
  progress,
  onCancel,
  cancelling,
}: {
  name: string;
  file: File | null;
  progress: BundleProgress | null;
  onCancel: () => void;
  cancelling: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="grid gap-5">
      <div>
        <h3 className="text-base font-semibold">{i18nT("Review")}</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {i18nT("Lodge checks the file and records it as the model's first version.")}
        </p>
      </div>
      <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-y-1 border-t pt-3 text-xs">
        <dt className="text-muted-foreground">{i18nT("Model")}</dt>
        <dd>{name}</dd>
        <dt className="text-muted-foreground">{i18nT("Finds")}</dt>
        <dd>{i18nT("Events in a video")}</dd>
        <dt className="text-muted-foreground">{i18nT("Model file")}</dt>
        <dd className="truncate">{file?.name ?? "—"}</dd>
        <dt className="text-muted-foreground">{i18nT("Runs on")}</dt>
        <dd>{i18nT("A GPU runner your team operates")}</dd>
      </dl>
      {progress !== null ? (
        <p className="text-xs text-muted-foreground">
          <BundleProgressStatus progress={progress} onCancel={onCancel} cancelling={cancelling} />
        </p>
      ) : null}
    </div>
  );
}
