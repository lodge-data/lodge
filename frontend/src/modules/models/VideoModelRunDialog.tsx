import { useEffect, useMemo, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  fetchModelTables,
  type ModelAsset,
  type ModelComputeCapacity,
  type ModelRun,
  type ModelRunKind,
  type ModelVersion,
  type ProjectModelTable,
} from "./api";
import { formatDuration, formatMicroUsd } from "./format";
import {
  createVideoRun,
  fetchProjectVideos,
  MODEL_INPUT_ROLE,
  versionRunKinds,
  type ProjectVideo,
} from "./videoModelApi";

interface Props {
  model: ModelAsset;
  capacity: ModelComputeCapacity;
  versions: ModelVersion[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (run: ModelRun) => void;
  /** Run the model's source at this revision over its base version (evaluate or train). */
  draft?: { revision: number; versionId: string; runKinds: ModelRunKind[] } | null;
  initialKind?: ModelRunKind;
  initialVersionId?: string;
}

const KIND_ORDER: ModelRunKind[] = ["batch_predict", "evaluate", "train"];

const fieldClass =
  "h-8 w-full rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

/** A version can take a run of this kind: predictions need approval, evaluation and training do not. */
function offersRun(version: ModelVersion, kind: ModelRunKind): boolean {
  if (version.state === "retired" || !versionRunKinds(version).includes(kind)) return false;
  return kind !== "batch_predict" || version.state === "approved";
}

/** Run a video events model over one project video on a self-hosted GPU runner. */
export function VideoModelRunDialog({
  model,
  capacity,
  versions,
  open,
  onOpenChange,
  onCreated,
  draft = null,
  initialKind,
  initialVersionId,
}: Props) {
  const { t: i18nT } = useI18n();
  const [kind, setKind] = useState<ModelRunKind>(initialKind ?? "batch_predict");
  useEffect(() => {
    if (open && initialKind) setKind(initialKind);
  }, [initialKind, open]);
  const [videos, setVideos] = useState<ProjectVideo[]>([]);
  const [tables, setTables] = useState<ProjectModelTable[]>([]);
  const [videoId, setVideoId] = useState("");
  const [tableId, setTableId] = useState("");
  const [contextId, setContextId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [profileId, setProfileId] = useState("");
  const [hours, setHours] = useState(2);
  const [submitting, setSubmitting] = useState(false);

  const profiles = useMemo(
    () => capacity.profiles.filter((profile) => profile.provider === "self_hosted"),
    [capacity.profiles],
  );
  // A draft run is judged by the draft's own lodge-model.json, whatever its base version offers.
  const kinds = useMemo(
    () =>
      draft
        ? KIND_ORDER.filter((candidate) => draft.runKinds.includes(candidate))
        : KIND_ORDER.filter((candidate) => versions.some((row) => offersRun(row, candidate))),
    [draft, versions],
  );
  const approved = useMemo(
    () =>
      draft
        ? versions.filter((row) => row.id === draft.versionId)
        : versions.filter((row) => offersRun(row, kind)),
    [draft, kind, versions],
  );
  const version = approved.find((row) => row.id === versionId) ?? null;
  const takesTable = version?.input_schema?.inputs?.[MODEL_INPUT_ROLE[kind]] === "datatable";
  const inputTable = tables.find((row) => row.id === tableId);
  const hasInput = takesTable ? Boolean(inputTable?.live_transaction_id) : Boolean(videoId);
  const takesContext = draft !== null || Boolean(version?.input_schema?.inputs?.context);

  useEffect(() => {
    if (!open || !versionId) return;
    let active = true;
    Promise.all([
      takesTable ? Promise.resolve([]) : fetchProjectVideos(model.project_id),
      takesTable || takesContext
        ? fetchModelTables(model.project_id, { includeColumns: false }) : Promise.resolve([]),
    ])
      .then(([videoRows, tableRows]) => {
        if (!active) return;
        setVideos(videoRows);
        setTables(tableRows.filter((row) => row.live_transaction_id));
        setVideoId((current) => current || videoRows[0]?.id || "");
      })
      .catch((error: unknown) =>
        toast.error(
          error instanceof Error ? error.message : i18nT("Failed to load model inputs"),
        ),
      );
    return () => {
      active = false;
    };
  }, [i18nT, model.project_id, open, versionId, takesTable, takesContext]);

  useEffect(() => {
    if (kinds.length > 0 && !kinds.includes(kind)) setKind(kinds[0]);
  }, [kind, kinds]);
  useEffect(() => {
    if (!open) {
      setVersionId("");
      return;
    }
    if (approved.some((row) => row.id === versionId)) return;
    const requestedVersion = draft?.versionId ?? initialVersionId;
    setVersionId(approved.find((row) => row.id === requestedVersion)?.id ?? "");
  }, [approved, draft?.versionId, initialVersionId, open, versionId]);
  useEffect(() => {
    if (!profiles.some((row) => row.id === profileId)) {
      setProfileId(profiles[0]?.id ?? "");
    }
  }, [profileId, profiles]);

  const profile = profiles.find((row) => row.id === profileId) ?? null;
  const profileHours = profile ? profile.max_runtime_seconds / 3600 : null;
  useEffect(() => {
    if (profileHours !== null) setHours((current) => Math.min(current, profileHours));
  }, [profileHours]);
  const runtime = profile
    ? Math.min(Math.max(60, Math.round(hours * 3600)), profile.max_runtime_seconds)
    : 3600;
  const reserved = profile
    ? Math.ceil((profile.hourly_rate_microusd * runtime) / 3600)
    : 0;
  const overBudget =
    reserved > capacity.per_run_limit_microusd ||
    reserved > capacity.monthly_remaining_microusd;
  const online = profile?.runners_online ?? 0;
  const context = tables.find((row) => row.id === contextId) ?? null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!profile || !version || !hasInput || overBudget) return;
    setSubmitting(true);
    try {
      const run = await createVideoRun(model.id, {
        runKind: kind,
        draftRevision: draft?.revision,
        computeProfileId: profile.id,
        versionId: version.id,
        input: takesTable && inputTable?.live_transaction_id
          ? { kind: "datatable", tableId: inputTable.id, transactionId: inputTable.live_transaction_id }
          : { kind: "video", videoId },
        context:
          takesContext && context?.live_transaction_id
            ? { tableId: context.id, transactionId: context.live_transaction_id }
            : null,
        maxRuntimeSeconds: runtime,
      });
      toast.success(i18nT("Run queued for a GPU runner"));
      onCreated(run);
      onOpenChange(false);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Failed to queue model run"),
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>
            {kind === "evaluate"
              ? i18nT("Evaluate model")
              : kind === "train"
                ? i18nT("Train model")
                : i18nT("Run on a video")}
          </DialogTitle>
          <DialogDescription>
            {kind === "evaluate"
              ? i18nT(
                  "Choose the evaluation data and model version. The model's evaluation code defines the scores it reports.",
                )
              : kind === "train"
                ? i18nT(
                    "Choose the training data and model version. A runner sends back a new candidate version to evaluate.",
                  )
                : i18nT(
                    "A GPU runner your team operates downloads the video, runs the approved model, and sends back a table of events.",
                  )}
            {draft ? ` ${i18nT("It runs your saved source over the version it started from.")}` : ""}
          </DialogDescription>
        </DialogHeader>
        <form className="grid gap-3" onSubmit={submit} data-testid="video-run-dialog">
          {kinds.length > 1 ? (
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("What to run")}
              <select
                className={fieldClass}
                value={kind}
                onChange={(event) => setKind(event.target.value as ModelRunKind)}
                data-testid="run-kind"
              >
                {kinds.map((candidate) => (
                  <option key={candidate} value={candidate}>
                    {candidate === "evaluate"
                      ? i18nT("Evaluation")
                      : candidate === "train"
                        ? i18nT("Training")
                        : i18nT("Predictions")}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {takesTable ? (
            <label className="grid gap-1 text-xs font-medium">
              {kind === "evaluate" ? i18nT("Evaluation dataset") : i18nT("Training dataset")}
              <select className={fieldClass} value={tableId} required
                aria-label={kind === "evaluate" ? i18nT("Evaluation dataset") : i18nT("Training dataset")}
                onChange={(event) => setTableId(event.target.value)}>
                <option value="">{i18nT("Choose a table")}</option>
                {tables.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.display_name} ({row.row_count ?? 0})
                  </option>
                ))}
              </select>
            </label>
          ) : <label className="grid gap-1 text-xs font-medium">
            {i18nT("Video")}
            <select
              className={fieldClass}
              value={videoId}
              onChange={(event) => setVideoId(event.target.value)}
              disabled={!version}
              required
            >
              {!version ? <option value="">{i18nT("Select")}</option> : null}
              {videos.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                  {row.duration_seconds ? ` · ${formatDuration(row.duration_seconds)}` : ""}
                </option>
              ))}
            </select>
          </label>}
          {version && takesTable && tables.length === 0 ? (
            <p className="text-xs text-destructive">{i18nT("Add a project table with a saved snapshot first.")}</p>
          ) : version && !takesTable && videos.length === 0 ? (
            <p className="text-xs text-destructive">
              {i18nT("Upload a video to this project first.")}
            </p>
          ) : null}
          {takesContext ? (
            <label className="grid gap-1 text-xs font-medium">
              {kind === "evaluate"
                ? i18nT("Labelled events table (optional)")
                : i18nT("Supporting table (optional)")}
              <select
                className={fieldClass}
                value={contextId}
                onChange={(event) => setContextId(event.target.value)}
              >
                <option value="">{i18nT("None")}</option>
                {tables.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.display_name} ({row.row_count ?? 0})
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <div className="grid grid-cols-2 gap-3">
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Model version")}
              <select
                className={fieldClass}
                value={versionId}
                onChange={(event) => setVersionId(event.target.value)}
                required
              >
                <option value="" disabled>{i18nT("Select")}</option>
                {approved.map((row) => (
                  <option key={row.id} value={row.id}>
                    {i18nT("Version {value0}", { value0: row.version })}
                  </option>
                ))}
              </select>
            </label>
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Longest it may run (hours)")}
              <Input
                type="number"
                min={0.5}
                step={0.5}
                max={profile ? profile.max_runtime_seconds / 3600 : 1}
                value={hours}
                onChange={(event) => setHours(Number(event.target.value))}
              />
            </label>
          </div>
          {approved.length === 0 ? (
            <p className="text-xs text-destructive">
              {kind === "batch_predict"
                ? i18nT("Approve an uploaded model version before running it.")
                : i18nT("No version of this model offers that yet.")}
            </p>
          ) : null}
          <label className="grid gap-1 text-xs font-medium">
            {i18nT("GPU runner")}
            <select
              className={fieldClass}
              value={profileId}
              onChange={(event) => setProfileId(event.target.value)}
              required
            >
              {profiles.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.display_name} · {formatMicroUsd(row.hourly_rate_microusd)}/hr
                </option>
              ))}
            </select>
          </label>
          {profiles.length === 0 ? (
            <p className="text-xs text-destructive">
              {i18nT("No self-hosted GPU runner is set up for this project. Ask an administrator.")}
            </p>
          ) : (
            <p
              className={online > 0 ? "text-xs text-emerald-700 dark:text-emerald-400" : "text-xs text-amber-700 dark:text-amber-300"}
              data-testid="runner-availability"
            >
              {online > 0
                ? i18nT("{value0} runner online and ready", { value0: online })
                : i18nT("No runner is online now. The run will wait until one connects.")}
            </p>
          )}
          <div className="grid grid-cols-2 border text-xs">
            <div className="border-r p-2">
              <span className="block text-muted-foreground">{i18nT("Maximum cost")}</span>
              <strong>{formatMicroUsd(reserved)}</strong>
            </div>
            <div className="p-2">
              <span className="block text-muted-foreground">{i18nT("Budget remaining")}</span>
              <strong>{formatMicroUsd(capacity.monthly_remaining_microusd)}</strong>
            </div>
          </div>
          {overBudget ? (
            <p className="text-xs text-destructive">
              {i18nT("This run could cost more than the remaining budget allows.")}
            </p>
          ) : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {i18nT("Cancel")}
            </Button>
            <Button
              type="submit"
              disabled={submitting || !profile || !version || !hasInput || overBudget}
            >
              {submitting ? i18nT("Queuing…") : i18nT("Run")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
