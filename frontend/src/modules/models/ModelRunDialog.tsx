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
  createModelRun,
  fetchModelTables,
  type ModelAsset,
  type ModelComputeCapacity,
  type ModelRun,
  type ModelRunKind,
  type ModelVersion,
  type ProjectModelTable,
} from "./api";
import { formatDuration, formatMicroUsd } from "./format";

interface Props {
  model: ModelAsset;
  capacity: ModelComputeCapacity;
  versions: ModelVersion[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (run: ModelRun) => void;
  initialKind?: ModelRunKind;
  preferredProfileId?: string | null;
}

const fieldClass =
  "h-8 w-full rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

function inputRole(kind: ModelRunKind): "train" | "evaluation" | "prediction" {
  if (kind === "train") return "train";
  if (kind === "evaluate") return "evaluation";
  return "prediction";
}

export function ModelRunDialog({
  model,
  capacity,
  versions,
  open,
  onOpenChange,
  onCreated,
  initialKind = "train",
  preferredProfileId,
}: Props) {
  const { t: i18nT } = useI18n();
  const [kind, setKind] = useState<ModelRunKind>(initialKind);
  const [tables, setTables] = useState<ProjectModelTable[]>([]);
  const [tableId, setTableId] = useState("");
  const eligibleProfiles = useMemo(() => {
    const runnerKind = model.training_spec.mode === "code" ? "approved_custom" : "builtin_tabular";
    return capacity.profiles.filter((profile) => {
      if (profile.runner_kind !== runnerKind) return false;
      if (runnerKind === "builtin_tabular") return true;
      return profile.code_id === model.training_spec.code_reference
        && profile.environment_id === model.training_spec.environment_reference;
    });
  }, [
    capacity.profiles,
    model.training_spec.code_reference,
    model.training_spec.environment_reference,
    model.training_spec.mode,
  ]);
  const hasPreferredProfile = eligibleProfiles.some(
    (profile) => profile.id === preferredProfileId,
  );
  const initialProfileId = hasPreferredProfile
    ? preferredProfileId ?? ""
    : eligibleProfiles[0]?.id ?? "";
  const [profileId, setProfileId] = useState(initialProfileId);
  const [profileOverridden, setProfileOverridden] = useState(!hasPreferredProfile);
  const [versionId, setVersionId] = useState("");
  const [instances, setInstances] = useState(1);
  const [runtime, setRuntime] = useState(3600);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setKind(initialKind);
    setProfileOverridden(!hasPreferredProfile);
    fetchModelTables(model.project_id)
      .then((rows) => {
        const versioned = rows.filter((row) => row.live_transaction_id);
        setTables(versioned);
        setTableId((current) => current || versioned[0]?.id || "");
      })
      .catch((error) =>
        toast.error(error?.message ?? i18nT("Failed to load tables")),
      );
  }, [hasPreferredProfile, i18nT, initialKind, model.project_id, open]);

  useEffect(() => {
    if (eligibleProfiles.some((profile) => profile.id === profileId)) return;
    setProfileId(initialProfileId);
  }, [eligibleProfiles, initialProfileId, profileId]);

  const eligibleVersions = useMemo(
    () =>
      versions.filter((version) =>
        kind === "batch_predict"
          ? version.state === "approved"
          : version.state !== "retired",
      ),
    [kind, versions],
  );
  useEffect(() => {
    if (kind === "train") return;
    if (eligibleVersions.some((version) => version.id === versionId)) return;
    setVersionId(eligibleVersions[0]?.id ?? "");
  }, [eligibleVersions, kind, versionId]);

  const table = tables.find((candidate) => candidate.id === tableId) ?? null;
  const profile =
    eligibleProfiles.find((candidate) => candidate.id === profileId) ?? null;
  const boundedRuntime = profile
    ? Math.min(runtime, profile.max_runtime_seconds)
    : runtime;
  const reservedCost = profile
    ? Math.ceil(
        (profile.hourly_rate_microusd * instances * boundedRuntime) / 3600,
      )
    : 0;
  const exceedsBudget =
    reservedCost > capacity.per_run_limit_microusd ||
    reservedCost > capacity.monthly_remaining_microusd;
  const concurrencyFull = capacity.active_runs >= capacity.max_concurrent_runs;
  const gpuConcurrencyFull =
    Boolean(profile?.gpu_count_per_instance) &&
    capacity.active_gpu_runs >= capacity.max_concurrent_gpu_runs;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!table?.live_transaction_id || !profile || exceedsBudget) return;
    setSubmitting(true);
    try {
      const run = await createModelRun(model.id, {
        run_kind: kind,
        compute_profile_id: profileOverridden ? profile.id : undefined,
        requested_instances: instances,
        max_runtime_seconds: boundedRuntime,
        inputs: [
          {
            role: inputRole(kind),
            table_id: table.id,
            transaction_id: table.live_transaction_id,
          },
        ],
        source_model_version_id: kind === "train" ? undefined : versionId,
        parameters: {},
      });
      toast.success(i18nT("Model run queued"));
      onCreated(run);
      onOpenChange(false);
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to queue model run"),
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Run model")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Azure compute is created for this job and released when it finishes.",
            )}
          </DialogDescription>
        </DialogHeader>
        <form className="grid gap-3" onSubmit={submit}>
          <div className="grid grid-cols-3 gap-3">
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Operation")}
              <select
                className={fieldClass}
                value={kind}
                onChange={(event) =>
                  setKind(event.target.value as ModelRunKind)
                }
              >
                <option value="train">{i18nT("Train")}</option>
                <option value="evaluate">{i18nT("Evaluate")}</option>
                <option value="batch_predict">{i18nT("Batch predict")}</option>
              </select>
            </label>
            <label className="col-span-2 grid gap-1 text-xs font-medium">
              {i18nT("Input table")}
              <select
                className={fieldClass}
                value={tableId}
                onChange={(event) => setTableId(event.target.value)}
                required
              >
                {tables.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.display_name} ({row.row_count ?? 0})
                  </option>
                ))}
              </select>
            </label>
          </div>
          {kind !== "train" ? (
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Model version")}
              <select
                className={fieldClass}
                value={versionId}
                onChange={(event) => setVersionId(event.target.value)}
                required
              >
                {eligibleVersions.map((version) => (
                  <option key={version.id} value={version.id}>
                    {i18nT("Version {value0}", { value0: version.version })} ·{" "}
                    {version.state}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label className="grid gap-1 text-xs font-medium">
            {i18nT("Compute")}
            <select
              className={fieldClass}
              value={profileId}
              onChange={(event) => {
                const next = eligibleProfiles.find(
                  (item) => item.id === event.target.value,
                );
                setProfileId(event.target.value);
                setProfileOverridden(event.target.value !== preferredProfileId);
                if (next) {
                  setInstances((current) =>
                    Math.min(current, next.max_instances),
                  );
                  setRuntime((current) =>
                    Math.min(current, next.max_runtime_seconds),
                  );
                }
              }}
              required
            >
              {eligibleProfiles.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.display_name} · {item.region} · {item.tier} ·{" "}
                  {formatMicroUsd(item.hourly_rate_microusd)}/hr
                  {item.runner_kind === "approved_custom"
                    ? ` · ${i18nT("Custom")}`
                    : ""}
                  {item.gpu_count_per_instance
                    ? ` · ${i18nT("GPU instances: {value0}", { value0: item.gpu_count_per_instance })}`
                    : ""}
                </option>
              ))}
            </select>
          </label>
          {eligibleProfiles.length === 0 ? (
            <p className="text-xs text-destructive">
              {model.training_spec.mode === "code"
                ? i18nT("No approved custom-code compute profile covers this project.")
                : i18nT("No approved no-code compute profile covers this project.")}
            </p>
          ) : null}
          <div className="grid grid-cols-2 gap-3">
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Instances")}
              <Input
                type="number"
                min={1}
                max={profile?.max_instances ?? 1}
                value={instances}
                onChange={(event) => setInstances(Number(event.target.value))}
              />
            </label>
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Runtime ceiling (seconds)")}
              <Input
                type="number"
                min={60}
                max={profile?.max_runtime_seconds ?? 60}
                value={boundedRuntime}
                onChange={(event) => setRuntime(Number(event.target.value))}
              />
            </label>
          </div>
          <div className="grid grid-cols-3 border text-xs">
            <div className="border-r p-2">
              <span className="block text-muted-foreground">
                {i18nT("Maximum reservation")}
              </span>
              <strong>{formatMicroUsd(reservedCost)}</strong>
            </div>
            <div className="border-r p-2">
              <span className="block text-muted-foreground">
                {i18nT("Budget remaining")}
              </span>
              <strong>
                {formatMicroUsd(capacity.monthly_remaining_microusd)}
              </strong>
            </div>
            <div className="p-2">
              <span className="block text-muted-foreground">
                {i18nT("Runtime ceiling")}
              </span>
              <strong>{formatDuration(boundedRuntime)}</strong>
            </div>
          </div>
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "Azure quota and regional capacity are checked immediately before submission. No data is staged if that check fails.",
            )}
          </p>
          {exceedsBudget ? (
            <p className="text-xs text-destructive">
              {i18nT("This reservation exceeds the run or monthly budget.")}
            </p>
          ) : null}
          {concurrencyFull || gpuConcurrencyFull ? (
            <p className="text-xs text-destructive">
              {i18nT("The current model-run concurrency limit is full.")}
            </p>
          ) : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
            >
              {i18nT("Cancel")}
            </Button>
            <Button
              type="submit"
              disabled={
                submitting ||
                !table?.live_transaction_id ||
                !profile ||
                exceedsBudget ||
                concurrencyFull ||
                gpuConcurrencyFull ||
                (kind !== "train" && !versionId)
              }
            >
              {submitting ? i18nT("Queuing…") : i18nT("Queue run")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
