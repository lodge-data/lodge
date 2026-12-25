import { useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { updateModel, type ModelAsset, type ModelComputeOption } from "./api";

interface Props {
  model: ModelAsset;
  computeProfiles: ModelComputeOption[];
  onChanged: (model: ModelAsset) => void;
  onRun: () => void;
  canRun: boolean;
}

type DevelopmentMode = "no_code" | "code";

const fieldClass =
  "h-8 w-full rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

export function ModelDevelopmentWorkbench({
  model,
  computeProfiles,
  onChanged,
  onRun,
  canRun,
}: Props) {
  const { t: i18nT } = useI18n();
  const spec = model.training_spec;
  const policy = model.release_policy;
  const [mode, setMode] = useState<DevelopmentMode>(
    spec.mode === "code" ? "code" : "no_code",
  );
  const [algorithm, setAlgorithm] = useState(String(spec.algorithm ?? "auto"));
  const [validationFolds, setValidationFolds] = useState(
    Number(spec.validation_folds ?? 5),
  );
  const [balanceClasses, setBalanceClasses] = useState(
    Boolean(spec.balance_classes ?? false),
  );
  const [codeReference, setCodeReference] = useState(
    String(spec.code_reference ?? ""),
  );
  const [environmentReference, setEnvironmentReference] = useState(
    String(spec.environment_reference ?? ""),
  );
  const [entrypoint, setEntrypoint] = useState(
    String(spec.entrypoint ?? "train.py"),
  );
  const [metric, setMetric] = useState(
    String(policy.primary_metric ?? "accuracy"),
  );
  const [threshold, setThreshold] = useState(Number(policy.minimum ?? 0));
  const [saving, setSaving] = useState(false);
  const customProfiles = computeProfiles.filter(
    (profile) => profile.runner_kind === "approved_custom",
  );

  useEffect(() => {
    setMode(model.training_spec.mode === "code" ? "code" : "no_code");
    setAlgorithm(String(model.training_spec.algorithm ?? "auto"));
    setValidationFolds(Number(model.training_spec.validation_folds ?? 5));
    setBalanceClasses(Boolean(model.training_spec.balance_classes ?? false));
    setCodeReference(String(model.training_spec.code_reference ?? ""));
    setEnvironmentReference(
      String(model.training_spec.environment_reference ?? ""),
    );
    setEntrypoint(String(model.training_spec.entrypoint ?? "train.py"));
    setMetric(String(model.release_policy.primary_metric ?? "accuracy"));
    setThreshold(Number(model.release_policy.minimum ?? 0));
  }, [model]);

  async function save() {
    if (
      mode === "code" &&
      (!codeReference.trim() || !environmentReference.trim())
    ) {
      toast.error(
        i18nT("Code mode requires immutable code and environment references."),
      );
      return;
    }
    setSaving(true);
    try {
      const next = await updateModel(model.id, {
        training_spec: {
          ...model.training_spec,
          mode,
          ...(mode === "no_code"
            ? {
                algorithm,
                validation_folds: validationFolds,
                balance_classes: balanceClasses,
              }
            : {
                code_reference: codeReference.trim(),
                environment_reference: environmentReference.trim(),
                entrypoint: entrypoint.trim(),
              }),
        },
        release_policy: {
          ...model.release_policy,
          primary_metric: metric.trim(),
          minimum: threshold,
        },
      });
      onChanged(next);
      toast.success(i18nT("Model configuration saved"));
    } catch (reason) {
      toast.error(
        reason instanceof Error
          ? reason.message
          : i18nT("Failed to save model"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="grid h-full min-h-0 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(15rem,0.42fr)]">
      <div className="min-h-0 overflow-auto border-r p-3">
        <div className="mb-3 flex h-8 items-center gap-1 border-b">
          <ModeButton
            active={mode === "no_code"}
            onClick={() => setMode("no_code")}
          >
            {i18nT("No-code")}
          </ModeButton>
          <ModeButton active={mode === "code"} onClick={() => setMode("code")}>
            {i18nT("Code")}
          </ModeButton>
        </div>
        {mode === "no_code" ? (
          <div className="grid max-w-3xl gap-3">
            <Field label={i18nT("Training strategy")}>
              <select
                className={fieldClass}
                value={algorithm}
                onChange={(event) => setAlgorithm(event.target.value)}
              >
                <option value="auto">
                  {i18nT("Automatic (gradient boosting)")}
                </option>
                <option value="linear">{i18nT("Linear / logistic")}</option>
                <option value="random_forest">{i18nT("Random forest")}</option>
                <option value="gradient_boosting">
                  {i18nT("Gradient boosting")}
                </option>
                <option value="neural_network">
                  {i18nT("Neural network")}
                </option>
              </select>
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label={i18nT("Validation folds")}>
                <Input
                  type="number"
                  min={2}
                  max={20}
                  value={validationFolds}
                  onChange={(event) =>
                    setValidationFolds(Number(event.target.value))
                  }
                />
              </Field>
              <label className="flex items-end gap-2 pb-1 text-xs font-medium">
                <input
                  type="checkbox"
                  checked={balanceClasses}
                  onChange={(event) => setBalanceClasses(event.target.checked)}
                />
                {i18nT("Balance rare classes")}
              </label>
            </div>
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Lodge records every candidate, parameter set, data hash, metric, environment, and cost. The best candidate still requires independent evaluation and approval.",
              )}
            </p>
          </div>
        ) : (
          <div className="grid max-w-3xl gap-3">
            <Field label={i18nT("Approved code runtime")}>
              <select
                className={fieldClass}
                value={`${codeReference}\n${environmentReference}`}
                onChange={(event) => {
                  const profile = customProfiles.find(
                    (candidate) =>
                      `${candidate.code_id}\n${candidate.environment_id}` ===
                      event.target.value,
                  );
                  setCodeReference(profile?.code_id ?? "");
                  setEnvironmentReference(profile?.environment_id ?? "");
                }}
              >
                <option value="">{i18nT("Select an approved runtime")}</option>
                {customProfiles.map((profile) => (
                  <option
                    key={profile.id}
                    value={`${profile.code_id}\n${profile.environment_id}`}
                  >
                    {profile.display_name} · {profile.code_id} ·{" "}
                    {profile.environment_id}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={i18nT("Entrypoint")}>
              <Input
                value={entrypoint}
                onChange={(event) => setEntrypoint(event.target.value)}
                placeholder={defineSourceText("train.py")}
              />
            </Field>
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Code runs only through an administrator-approved custom runner and immutable Azure assets. Lodge still pins inputs, enforces quota and budgets, captures logs, and verifies result manifests.",
              )}
            </p>
          </div>
        )}
      </div>
      <aside className="min-h-0 overflow-auto p-3">
        <h3 className="mb-2 text-xs font-semibold">{i18nT("Release gate")}</h3>
        <div className="grid gap-3">
          <Field label={i18nT("Primary metric")}>
            <Input
              value={metric}
              onChange={(event) => setMetric(event.target.value)}
            />
          </Field>
          <Field label={i18nT("Minimum value")}>
            <Input
              type="number"
              step="any"
              value={threshold}
              onChange={(event) => setThreshold(Number(event.target.value))}
            />
          </Field>
          <div className="border-t pt-2 text-xs">
            <span className="text-muted-foreground">
              {i18nT("Input contract")}
            </span>
            <p className="mt-1 font-mono">
              {model.input_schema.columns?.length ?? 0} {i18nT("features")} →{" "}
              {model.target_column}
            </p>
            <p className="mt-1 text-muted-foreground">
              {i18nT(
                "Schema and table transactions are pinned for every run; later table edits cannot change submitted evidence.",
              )}
            </p>
          </div>
          <div className="flex justify-end gap-2 border-t pt-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => void save()}
              disabled={saving}
            >
              {saving ? i18nT("Saving…") : i18nT("Save")}
            </Button>
            <Button size="sm" onClick={onRun} disabled={!canRun}>
              {i18nT("Configure run")}
            </Button>
          </div>
          {!canRun ? (
            <p className="text-xs text-amber-700 dark:text-amber-300">
              {i18nT(
                "Approved Azure compute must be configured before a run can be submitted.",
              )}
            </p>
          ) : null}
        </div>
      </aside>
    </div>
  );
}

function ModeButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "h-8 border-b-2 px-3 text-xs",
        active
          ? "border-foreground font-medium"
          : "border-transparent text-muted-foreground",
      )}
    >
      {children}
    </button>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="grid gap-1 text-xs font-medium">
      {label}
      {children}
    </label>
  );
}
