import { useState } from "react";

import { extractErrorMessage } from "@/api/response";
import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  formatMicroUsd,
  microUsdToUsd as toUsd,
  usdToMicroUsd as toMicro,
} from "@/modules/models/format";
import { updateTenantBudget, type ComputePolicyRow } from "./modelComputeAdminApi";

/** Edits the organization-wide model compute budget and how many runs may go at once. */
export function ComputeBudgetWalkthrough({
  tenantId,
  policy,
  onClose,
  onSaved,
}: {
  tenantId: string;
  policy: ComputePolicyRow;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [monthly, setMonthly] = useState(toUsd(policy.monthly_budget_microusd));
  const [perRun, setPerRun] = useState(toUsd(policy.per_run_limit_microusd));
  const [runs, setRuns] = useState(policy.max_concurrent_runs);
  const [gpuRuns, setGpuRuns] = useState(policy.max_concurrent_gpu_runs);
  const valid =
    monthly >= 0 &&
    perRun >= 0 &&
    perRun <= monthly &&
    Number.isInteger(runs) &&
    runs >= 1 &&
    runs <= 1024 &&
    Number.isInteger(gpuRuns) &&
    gpuRuns >= 0 &&
    gpuRuns <= runs;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await updateTenantBudget(tenantId, policy, {
        monthlyMicrousd: toMicro(monthly),
        perRunMicrousd: toMicro(perRun),
        maxConcurrentRuns: runs,
        maxConcurrentGpuRuns: gpuRuns,
      });
      onSaved();
      onClose();
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Could not save the budget.")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => !open && onClose()}
      title={i18nT("Model compute budget")}
      steps={[i18nT("Limits"), i18nT("Review")]}
      step={step}
      busy={busy}
      error={error}
      canContinue={valid}
      onBack={() => setStep(0)}
      onContinue={() => setStep(1)}
      onSubmit={() => void save()}
      submitLabel={i18nT("Save budget")}
      submitTestId="compute-budget-submit"
    >
      {step === 0 ? (
        <div className="space-y-3 text-sm" data-testid="compute-budget-limits">
          <p>
            {i18nT(
              "These limits apply to every project that has no budget of its own. A run is refused when it would go past them.",
            )}
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 sm:items-end">
            <label className="block space-y-1">
              <span>{i18nT("Monthly budget (USD)")}</span>
              <Input type="number" min={0} value={monthly} onChange={(event) => setMonthly(Number(event.target.value))} data-testid="compute-budget-monthly" />
            </label>
            <label className="block space-y-1">
              <span>{i18nT("Most one run may cost (USD)")}</span>
              <Input type="number" min={0} value={perRun} onChange={(event) => setPerRun(Number(event.target.value))} />
            </label>
            <label className="block space-y-1">
              <span>{i18nT("Runs at the same time")}</span>
              <Input type="number" min={1} max={1024} step={1} value={runs} onChange={(event) => setRuns(Number(event.target.value))} />
            </label>
            <label className="block space-y-1">
              <ConfigurationFieldLabel
                label={i18nT("GPU runs at the same time")}
                help={i18nT("Of the runs at the same time, how many may use a GPU. Zero turns GPU runs off.")}
              />
              <Input type="number" min={0} max={1024} step={1} value={gpuRuns} onChange={(event) => setGpuRuns(Number(event.target.value))} />
            </label>
          </div>
          {perRun > monthly ? (
            <p className="text-xs text-destructive">{i18nT("One run cannot cost more than the monthly budget.")}</p>
          ) : null}
          {gpuRuns > runs ? (
            <p className="text-xs text-destructive">{i18nT("GPU runs cannot exceed runs at the same time.")}</p>
          ) : null}
        </div>
      ) : (
        <dl className="grid grid-cols-[12rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm" data-testid="compute-budget-review">
          <dt className="text-muted-foreground">{i18nT("Monthly budget")}</dt>
          <dd>{formatMicroUsd(toMicro(monthly))}</dd>
          <dt className="text-muted-foreground">{i18nT("Most one run may cost")}</dt>
          <dd>{formatMicroUsd(toMicro(perRun))}</dd>
          <dt className="text-muted-foreground">{i18nT("Runs at the same time")}</dt>
          <dd>{runs}</dd>
          <dt className="text-muted-foreground">{i18nT("GPU runs at the same time")}</dt>
          <dd>{gpuRuns}</dd>
        </dl>
      )}
    </ConfigurationWalkthrough>
  );
}
