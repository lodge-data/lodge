import {
  IconUpload,
  IconPlayerPlay,
  IconArrowsExchange,
  IconCheck,
} from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatBytes } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type { ModelRun, ModelVersion } from "./api";
import {
  BUNDLE_ACCEPT,
  approveBundleVersion,
  approvalEvaluations,
  approveVersionOnEvaluation,
  switchVersionPipelines,
  type BundleProgress,
  uploadBundleVersion,
  versionRunKinds,
} from "./videoModelApi";
import { isBundleJobCancelled } from "./bundleJobs";
import { useBundleJob } from "./useBundleJob";
import { BundleProgressStatus } from "./VideoBundleStep";
import { VersionPipelineSwitch } from "./VersionPipelineSwitch";
import {
  pipelinesToSwitch,
  usePipelinesRunningModel,
} from "./versionPipelines";

interface Props {
  projectId: string;
  modelId: string;
  versions: ModelVersion[];
  runs: ModelRun[];
  onVersionChanged: (version: ModelVersion) => void;
  /** Open the evaluation dialog for this version. */
  onEvaluate: (version: ModelVersion) => void;
}

function metricsText(run: ModelRun): string {
  return Object.entries(run.result_summary?.metrics ?? {})
    .map(
      ([name, value]) =>
        `${name} ${Number.isInteger(value) ? value : value.toPrecision(4)}`,
    )
    .join(", ");
}

/** Uploaded model bundles: upload a new version, and approve one with a note. */
export function VideoModelVersions({
  projectId,
  modelId,
  versions,
  runs,
  onVersionChanged,
  onEvaluate,
}: Props) {
  const { t: i18nT } = useI18n();
  const input = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState<BundleProgress | null>(null);
  const bundleJob = useBundleJob();
  const [approving, setApproving] = useState<ModelVersion | null>(null);
  const [note, setNote] = useState("");
  const [evaluationId, setEvaluationId] = useState("");
  const [saving, setSaving] = useState(false);
  const [switching, setSwitching] = useState<ModelVersion | null>(null);
  const [selectedPipelines, setSelectedPipelines] = useState<string[]>([]);
  const pipelineVersion = approving ?? switching;
  const pipelines = usePipelinesRunningModel(modelId, pipelineVersion !== null);
  const evaluations = approving ? approvalEvaluations(runs, approving) : [];
  const onEvaluation =
    evaluationId !== "" && evaluations.some((run) => run.id === evaluationId);
  // A version Lodge trained is approved only on an evaluation whose data training never read.
  const needsEvaluation = approving?.source_kind === "training_run";
  const canApprove = onEvaluation || (!needsEvaluation && note.trim() !== "");

  useEffect(() => {
    if (pipelineVersion)
      setSelectedPipelines(pipelinesToSwitch(pipelines.rows, pipelineVersion));
  }, [pipelines.rows, pipelineVersion]);

  /** Switch the selected pipelines to ``version``; false (already reported) when it failed. */
  async function switchPipelines(version: ModelVersion): Promise<boolean> {
    if (selectedPipelines.length === 0) return true;
    try {
      await switchVersionPipelines(modelId, version.id, selectedPipelines);
      toast.success(
        i18nT("Version {value0} now runs in {value1} pipelines", {
          value0: version.version,
          value1: selectedPipelines.length,
        }),
      );
      return true;
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("The pipelines were not switched"),
      );
      return false;
    }
  }

  async function upload(file: File) {
    setUploading({ stage: "upload", percent: 0 });
    try {
      const version = await uploadBundleVersion(projectId, modelId, file, (progress) => {
        setUploading(progress);
        if (progress.stage === "register") bundleJob.track(progress.job);
      });
      onVersionChanged(version);
      toast.success(
        i18nT("Version {value0} is ready for approval", {
          value0: version.version,
        }),
      );
    } catch (error) {
      if (isBundleJobCancelled(error)) {
        toast.message(i18nT("Upload stopped. No version was created."));
      } else {
        toast.error(
          error instanceof Error
            ? error.message
            : i18nT("The bundle was not accepted"),
        );
      }
    } finally {
      setUploading(null);
      bundleJob.reset();
      if (input.current) input.current.value = "";
    }
  }

  async function approve() {
    if (!approving || !canApprove) return;
    setSaving(true);
    try {
      const approved = onEvaluation
        ? await approveVersionOnEvaluation(
            modelId,
            approving.id,
            evaluationId,
            note,
          )
        : await approveBundleVersion(modelId, approving.id, note.trim());
      onVersionChanged(approved);
      toast.success(i18nT("Model version approved"));
      // The version is approved either way; a failed switch can be retried from "Use in pipelines".
      await switchPipelines(approved);
      setApproving(null);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Approval failed"),
      );
    } finally {
      setSaving(false);
    }
  }

  async function confirmSwitch() {
    if (!switching) return;
    setSaving(true);
    // On failure the dialog stays open to retry; switchPipelines already reported why.
    if (await switchPipelines(switching)) setSwitching(null);
    setSaving(false);
  }

  return (
    <div
      className="flex h-full min-h-0 flex-col gap-2"
      data-testid="video-model-versions"
    >
      <div className="flex h-7 shrink-0 items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
          {uploading === null ? (
            i18nT("Each upload becomes a new version that runs only after approval.")
          ) : (
            <BundleProgressStatus
              progress={uploading}
              cancelling={bundleJob.cancelling}
              onCancel={bundleJob.stop}
            />
          )}
        </span>
        <input
          ref={input}
          type="file"
          accept={BUNDLE_ACCEPT}
          className="hidden"
          data-testid="bundle-file-input"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void upload(file);
          }}
        />
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              size="sm"
              variant="outline"
              disabled={uploading !== null}
              onClick={() => input.current?.click()}
              aria-label={i18nT("Upload a model bundle")}
            >
              <IconUpload className="h-3.5 w-3.5" />
              {i18nT("Upload bundle")}
            </Button>
          </TooltipTrigger>
          <TooltipContent>
            {i18nT("A .tar.gz or .zip with lodge-model.json at its root")}
          </TooltipContent>
        </Tooltip>
      </div>
      {versions.length === 0 ? (
        <div className="border border-dashed p-6 text-center text-xs text-muted-foreground">
          {i18nT("Upload the model's code bundle to create its first version.")}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-auto border">
          <table
            className="min-w-[32rem] w-full table-fixed text-left text-xs"
            data-testid="model-versions-table"
          >
            <thead className="sticky top-0 z-10 bg-background text-muted-foreground">
              <tr className="border-b">
                <th className="w-[11%] px-2 py-1.5 font-medium">
                  {i18nT("Version")}
                </th>
                <th className="w-[13%] px-2 py-1.5 font-medium">
                  {i18nT("State")}
                </th>
                <th className="w-[28%] px-2 py-1.5 font-medium">
                  {i18nT("Bundle")}
                </th>
                <th className="w-[26%] px-2 py-1.5 font-medium">
                  {i18nT("Approval")}
                </th>
                <th className="w-[22%] px-2 py-1.5 font-medium" />
              </tr>
            </thead>
            <tbody>
              {versions.map((version) => {
                const bundle = version.training_summary.bundle;
                return (
                  <tr key={version.id} className="border-b align-top">
                    <td className="px-2 py-2 font-medium">
                      {i18nT("Version {value0}", { value0: version.version })}
                    </td>
                    <td className="px-2 py-2">
                      {version.state === "candidate"
                        ? i18nT("Needs approval")
                        : version.state === "approved"
                          ? i18nT("Approved")
                          : i18nT("Retired")}
                    </td>
                    <td className="px-2 py-2">
                      <span className="block truncate" title={bundle?.filename}>
                        {bundle?.filename ?? "—"}
                      </span>
                      <span className="block text-caption text-muted-foreground">
                        {formatBytes(version.artifact_size_bytes)} ·{" "}
                        <span className="font-mono">
                          {version.artifact_sha256.slice(0, 12)}
                        </span>
                      </span>
                    </td>
                    <td className="px-2 py-2">
                      {version.approval_note ? (
                        <span
                          className="line-clamp-2"
                          title={version.approval_note}
                        >
                          {version.approval_note}
                        </span>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="flex justify-end gap-1 whitespace-nowrap px-2 py-2">
                      {versionRunKinds(version).includes("evaluate") &&
                      version.state !== "retired" ? (
                        <CompactIconButton
                          label={i18nT("Evaluate…")}
                          onClick={() => onEvaluate(version)}
                        >
                          <IconPlayerPlay className="h-3.5 w-3.5" />
                        </CompactIconButton>
                      ) : null}
                      {version.state === "approved" ? (
                        <CompactIconButton
                          label={i18nT("Use in pipelines…")}
                          onClick={() => setSwitching(version)}
                        >
                          <IconArrowsExchange className="h-3.5 w-3.5" />
                        </CompactIconButton>
                      ) : null}
                      {version.state === "candidate" ? (
                        <CompactIconButton
                          label={i18nT("Approve…")}
                          onClick={() => {
                            setNote("");
                            setEvaluationId(
                              approvalEvaluations(runs, version)[0]?.id ?? "",
                            );
                            setApproving(version);
                          }}
                        >
                          <IconCheck className="h-3.5 w-3.5" />
                        </CompactIconButton>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <Dialog
        open={approving !== null}
        onOpenChange={(open) => !open && setApproving(null)}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {i18nT("Approve version {value0}", {
                value0: approving?.version ?? "",
              })}
            </DialogTitle>
            <DialogDescription>
              {i18nT(
                "Approved code runs on your GPU runner with that machine's access. Approve on an evaluation of this version, or say how you checked it.",
              )}
            </DialogDescription>
          </DialogHeader>
          {evaluations.length > 0 ? (
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Evidence")}
              <select
                className="h-8 rounded border border-input bg-background px-2 text-sm"
                value={evaluationId}
                onChange={(event) => setEvaluationId(event.target.value)}
                data-testid="approval-evidence"
              >
                {needsEvaluation ? null : (
                  <option value="">{i18nT("My own review")}</option>
                )}
                {evaluations.map((run) => (
                  <option key={run.id} value={run.id}>
                    {i18nT("Evaluation {value0}", {
                      value0: run.id.slice(0, 8),
                    })}
                    {metricsText(run) ? ` · ${metricsText(run)}` : ""}
                  </option>
                ))}
              </select>
            </label>
          ) : needsEvaluation ? (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Lodge trained this version, so it is approved on an evaluation of rows it was not trained on. Evaluate it first.",
              )}
            </p>
          ) : null}
          <textarea
            autoFocus
            className="min-h-24 rounded border bg-background p-2 text-sm"
            value={note}
            maxLength={4000}
            onChange={(event) => setNote(event.target.value)}
            placeholder={
              onEvaluation
                ? i18nT("Optional: anything else you checked")
                : i18nT(
                    "For example: reviewed the code and checked results on three games",
                  )
            }
            aria-label={i18nT("Approval note")}
          />
          {approving ? (
            <VersionPipelineSwitch
              version={approving}
              rows={pipelines.rows}
              loading={pipelines.loading}
              failed={pipelines.failed}
              selected={selectedPipelines}
              onSelectedChange={setSelectedPipelines}
            />
          ) : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setApproving(null)}>
              {i18nT("Cancel")}
            </Button>
            <Button
              disabled={saving || !canApprove}
              onClick={() => void approve()}
            >
              {saving
                ? i18nT("Approving…")
                : selectedPipelines.length > 0
                  ? i18nT("Approve and use in {value0} pipelines", {
                      value0: selectedPipelines.length,
                    })
                  : i18nT("Approve")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog
        open={switching !== null}
        onOpenChange={(open) => !open && setSwitching(null)}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {i18nT("Use version {value0} in pipelines", {
                value0: switching?.version ?? "",
              })}
            </DialogTitle>
            <DialogDescription>
              {i18nT(
                "Each pipeline's Predict step for this model runs the version you choose from its next run on. Its triggers stay as they are.",
              )}
            </DialogDescription>
          </DialogHeader>
          {switching ? (
            <VersionPipelineSwitch
              version={switching}
              rows={pipelines.rows}
              loading={pipelines.loading}
              failed={pipelines.failed}
              selected={selectedPipelines}
              onSelectedChange={setSelectedPipelines}
            />
          ) : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setSwitching(null)}>
              {i18nT("Cancel")}
            </Button>
            <Button
              disabled={saving || selectedPipelines.length === 0}
              onClick={() => void confirmSwitch()}
            >
              {saving ? i18nT("Switching…") : i18nT("Use in pipelines")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
