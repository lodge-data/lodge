import { useEditorSession } from "@/hooks/useEditorSession";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";
import { cn } from "@/lib/utils";
import {
  createModel,
  fetchModelTables,
  type ModelAsset,
  type ModelTaskType,
  type ProjectModelTable,
} from "./api";
import { VideoBundleReview, VideoBundleStep } from "./VideoBundleStep";
import { isBundleJobCancelled } from "./bundleJobs";
import { useBundleJob } from "./useBundleJob";
import { type BundleProgress, createVideoModel, uploadBundleVersion } from "./videoModelApi";

interface Props {
  projectId: string;
  /** The folder a new model lands in unless the person changes it. */
  defaultFolderId?: string;
  open: boolean;
  onCancel: () => void;
  onCreated: (model: ModelAsset) => void;
}

const STEPS = [
  "Name the model",
  "Choose what it predicts",
  "Bind governed training data",
  "Choose how it is built",
] as const;
const VIDEO_STEPS = [
  "Name the model",
  "Choose what it predicts",
  "Upload the model",
  "Review",
] as const;
const fieldClass =
  "h-8 w-full rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

export function ModelCreationWorkbench({
  projectId,
  defaultFolderId,
  open,
  onCancel,
  onCreated,
}: Props) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [tables, setTables] = useState<ProjectModelTable[]>([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [taskType, setTaskType] = useState<ModelTaskType>("classification");
  const [developmentMode, setDevelopmentMode] = useState<"no_code" | "code">(
    "no_code",
  );
  const [algorithm, setAlgorithm] = useState("auto");
  const [tableId, setTableId] = useState("");
  const [targetColumn, setTargetColumn] = useState("");
  const [entityKeyColumn, setEntityKeyColumn] = useState("");
  const [bundle, setBundle] = useState<File | null>(null);
  const [bundleProgress, setBundleProgress] = useState<BundleProgress | null>(null);
  const bundleJob = useBundleJob();
  const videoModel = taskType === "video_events";
  const destination = useCreateDestination(projectId, defaultFolderId, open);
  const folderId = destination.folder?.id;

  useEditorSession(open, projectId, () => {
    setStep(0);
    setError(null);
    setName("");
    setDescription("");
    setTaskType("classification");
    setDevelopmentMode("no_code");
    setAlgorithm("auto");
    setTargetColumn("");
    setEntityKeyColumn("");
    setBundle(null);
    setBundleProgress(null);
    bundleJob.reset();
    let active = true;
    setLoading(true);
    fetchModelTables(projectId)
      .then((rows) => {
        if (!active) return;
        const versioned = rows.filter((row) => row.live_transaction_id);
        setTables(versioned);
        setTableId((current) =>
          versioned.some((row) => row.id === current)
            ? current
            : (versioned[0]?.id ?? ""),
        );
      })
      .catch((reason: unknown) => {
        if (active)
          setError(
            reason instanceof Error
              ? reason.message
              : i18nT("Failed to load tables"),
          );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  });

  const selectedTable = useMemo(
    () => tables.find((table) => table.id === tableId) ?? null,
    [tableId, tables],
  );
  const columns = useMemo(() => selectedTable?.columns ?? [], [selectedTable]);
  useEffect(() => {
    if (targetColumn && columns.some((column) => column.name === targetColumn))
      return;
    setTargetColumn(columns[columns.length - 1]?.name ?? "");
  }, [columns, targetColumn]);

  const canContinue =
    (step !== 0 || Boolean(name.trim() && folderId)) &&
    (step !== 2 ||
      (videoModel
        ? Boolean(bundle)
        : Boolean(selectedTable?.live_transaction_id && targetColumn)));

  async function submitVideoModel() {
    if (!bundle || !name.trim() || !folderId) return;
    setSubmitting(true);
    setError(null);
    let model: ModelAsset | null = null;
    try {
      model = await createVideoModel(
        projectId,
        { name: name.trim(), description: description.trim() || undefined },
        folderId,
      );
      await uploadBundleVersion(
        projectId,
        model.id,
        bundle,
        (progress) => {
          setBundleProgress(progress);
          if (progress.stage === "register") bundleJob.track(progress.job);
        },
        folderId,
      );
      toast.success(i18nT("Model created. Approve version 1 to run it."));
      onCreated(model);
    } catch (reason) {
      const message =
        reason instanceof Error ? reason.message : i18nT("Failed to create model");
      if (model && isBundleJobCancelled(reason)) {
        toast.message(
          i18nT("The model was created without a version because the upload was stopped."),
        );
        onCreated(model);
      } else if (model) {
        toast.error(
          i18nT("The model was created but its bundle was not accepted: {value0}", {
            value0: message,
          }),
        );
        onCreated(model);
      } else {
        setError(message);
      }
    } finally {
      setSubmitting(false);
      setBundleProgress(null);
      bundleJob.reset();
    }
  }

  async function submit() {
    if (videoModel) return submitVideoModel();
    if (
      !selectedTable?.live_transaction_id ||
      !targetColumn ||
      !name.trim() ||
      !folderId
    )
      return;
    setSubmitting(true);
    setError(null);
    try {
      const model = await createModel(projectId, {
        name: name.trim(),
        description: description.trim() || undefined,
        task_type: taskType,
        training_table_id: selectedTable.id,
        training_transaction_id: selectedTable.live_transaction_id,
        target_column: targetColumn,
        entity_key_column: entityKeyColumn || undefined,
        training_spec: {
          mode: developmentMode,
          ...(developmentMode === "no_code" ? { algorithm } : {}),
        },
        release_policy: {
          frozen_evaluation_required: true,
          full_context_required: true,
        },
      }, folderId);
      toast.success(i18nT("Model created"));
      onCreated(model);
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : i18nT("Failed to create model"),
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open={open}
      onOpenChange={(next) => !next && onCancel()}
      title={i18nT("New model")}
      steps={videoModel ? VIDEO_STEPS : STEPS}
      step={step}
      busy={submitting || loading}
      error={error}
      canContinue={canContinue}
      onBack={() => setStep((current) => current - 1)}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void submit()}
      submitLabel={i18nT("Create model")}
      submitTestId="create-model-submit"
    >
      <div data-testid="model-creation-workbench">
        {step === 0 ? (
        <Step
          title={i18nT("What are you building?")}
          detail={i18nT(
            "Give the model a name people can recognize in the portfolio and resolution setup.",
          )}
        >
          <label className="grid gap-1 text-xs font-medium">
            {i18nT("Model name")}
            <Input
              autoFocus
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <label className="grid gap-1 text-xs font-medium">
            {i18nT("What will people use it for?")}
            <textarea
              className="min-h-24 rounded border bg-background p-2 text-sm"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder={i18nT("A short, plain-language purpose")}
            />
          </label>
          <CreateDestinationField
            projectId={projectId}
            destination={destination}
            disabled={submitting}
          />
        </Step>
        ) : null}
        {step === 1 ? (
        <Step
          title={i18nT("What should the model predict?")}
          detail={i18nT(
            "Choose the outcome shape. Lodge will derive the exact prediction contract from your data next.",
          )}
        >
          <Choice
            selected={taskType === "classification"}
            title={i18nT("A category")}
            detail={i18nT(
              "Use for labels such as approved or rejected, a team, a class, or a resolution outcome.",
            )}
            onClick={() => setTaskType("classification")}
          />
          <Choice
            selected={taskType === "regression"}
            title={i18nT("A number")}
            detail={i18nT(
              "Use for continuous values such as a score, amount, duration, or forecast.",
            )}
            onClick={() => setTaskType("regression")}
          />
          <Choice
            selected={taskType === "video_events"}
            title={i18nT("Events in a video (bring your own model)")}
            detail={i18nT(
              "Upload a model you trained elsewhere. A GPU runner your team operates watches each video and returns a table of events.",
            )}
            onClick={() => setTaskType("video_events")}
          />
        </Step>
        ) : null}
        {step === 2 && videoModel ? (
          <VideoBundleStep file={bundle} onFile={setBundle} />
        ) : null}
        {step === 3 && videoModel ? (
          <VideoBundleReview
            name={name}
            file={bundle}
            progress={bundleProgress}
            cancelling={bundleJob.cancelling}
            onCancel={bundleJob.stop}
          />
        ) : null}
        {step === 2 && !videoModel ? (
        <Step
          title={i18nT("Which data teaches the model?")}
          detail={i18nT(
            "Lodge pins the selected table version now, so later edits cannot silently change this model.",
          )}
        >
          {tables.length === 0 && !loading ? (
            <div className="border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive">
              {i18nT("Create or commit a Data Table before creating a model.")}
            </div>
          ) : null}
          <label className="grid gap-1 text-xs font-medium">
            {i18nT("Training table")}
            <select
              className={fieldClass}
              value={tableId}
              onChange={(event) => setTableId(event.target.value)}
              disabled={loading}
            >
              {tables.map((table) => (
                <option key={table.id} value={table.id}>
                  {table.display_name} · {table.row_count ?? 0} rows
                </option>
              ))}
            </select>
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="grid gap-1 text-xs font-medium">
              <ConfigurationFieldLabel
                label={i18nT("Answer column")}
                help={i18nT(
                  "The value the model learns to predict. Lodge excludes it from the input features.",
                )}
              />
              <select
                className={fieldClass}
                value={targetColumn}
                onChange={(event) => setTargetColumn(event.target.value)}
              >
                {columns.map((column) => (
                  <option key={column.name} value={column.name}>
                    {column.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="grid gap-1 text-xs font-medium">
              <ConfigurationFieldLabel
                label={i18nT("Row identity")}
                help={i18nT(
                  "Optional stable key used to trace predictions back to the source row. It is not a training feature.",
                )}
              />
              <select
                className={fieldClass}
                value={entityKeyColumn}
                onChange={(event) => setEntityKeyColumn(event.target.value)}
              >
                <option value="">{i18nT("No stable row key")}</option>
                {columns
                  .filter((column) => column.name !== targetColumn)
                  .map((column) => (
                    <option key={column.name} value={column.name}>
                      {column.name}
                    </option>
                  ))}
              </select>
            </label>
          </div>
        </Step>
        ) : null}
        {step === 3 && !videoModel ? (
        <Step
          title={i18nT("How should Lodge build it?")}
          detail={i18nT(
            "You can refine implementation and compute in the Build workbench after creation.",
          )}
        >
          <Choice
            selected={developmentMode === "no_code"}
            title={i18nT("Lodge chooses the training pipeline")}
            detail={i18nT(
              "Best default. Lodge trains an approved tabular algorithm under the same frozen contract.",
            )}
            onClick={() => setDevelopmentMode("no_code")}
          />
          <Choice
            selected={developmentMode === "code"}
            title={i18nT("Use approved custom code")}
            detail={i18nT(
              "Choose this when the model needs a governed code and environment binding.",
            )}
            onClick={() => setDevelopmentMode("code")}
          />
          {developmentMode === "no_code" ? (
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Training strategy")}
              <select
                className={fieldClass}
                value={algorithm}
                onChange={(event) => setAlgorithm(event.target.value)}
              >
                <option value="auto">
                  {i18nT("Automatic (gradient boosting)")}
                </option>
                <option value="gradient_boosting">
                  {i18nT("Gradient boosting")}
                </option>
                <option value="random_forest">{i18nT("Random forest")}</option>
                <option value="linear">{i18nT("Linear model")}</option>
                <option value="neural_network">{i18nT("Neural network")}</option>
              </select>
            </label>
          ) : null}
          <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-y-1 border-t pt-3 text-xs">
            <dt className="text-muted-foreground">{i18nT("Model")}</dt>
            <dd>{name}</dd>
            <dt className="text-muted-foreground">{i18nT("Prediction")}</dt>
            <dd>
              {taskType === "classification"
                ? i18nT("Category")
                : i18nT("Number")}
            </dd>
            <dt className="text-muted-foreground">{i18nT("Training data")}</dt>
            <dd>{selectedTable?.display_name ?? "—"}</dd>
            <dt className="text-muted-foreground">{i18nT("Answer")}</dt>
            <dd className="font-mono">{targetColumn || "—"}</dd>
            <dt className="text-muted-foreground">{i18nT("Governance")}</dt>
            <dd>{i18nT("Frozen evaluation and full context required")}</dd>
          </dl>
        </Step>
        ) : null}
      </div>
    </ConfigurationWalkthrough>
  );
}

function Step({
  title,
  detail,
  children,
}: {
  title: string;
  detail: string;
  children: React.ReactNode;
}) {
  return (
    <div className="grid gap-5">
      <div>
        <h3 className="text-base font-semibold">{title}</h3>
        <p className="mt-1 text-sm text-muted-foreground">{detail}</p>
      </div>
      {children}
    </div>
  );
}

function Choice({
  selected,
  title,
  detail,
  onClick,
}: {
  selected: boolean;
  title: string;
  detail: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "grid gap-1 border px-3 py-3 text-left",
        selected
          ? "border-foreground bg-muted/40"
          : "border-border hover:bg-surface-hover",
      )}
    >
      <strong className="text-sm">{title}</strong>
      <span className="text-xs text-muted-foreground">{detail}</span>
    </button>
  );
}
