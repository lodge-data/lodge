import { Link } from "react-router-dom";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { cancelModelRun, type ModelRun } from "./api";
import { formatMicroUsd } from "./format";
import { runDetailText, runPercent, runStepText } from "./runPresentation";

const activeStatuses = new Set(["queued", "provisioning", "running", "cancelling"]);

function statusClass(status: string): string {
  if (status === "succeeded") return "text-emerald-600 dark:text-emerald-400";
  if (status === "failed") return "text-destructive";
  if (status === "cancelled") return "text-muted-foreground";
  return "text-amber-600 dark:text-amber-400";
}

interface Props {
  projectId: string;
  runs: ModelRun[];
  onChanged: (run: ModelRun) => void;
}

export function ModelRunsTable({ projectId, runs, onChanged }: Props) {
  const { t: i18nT } = useI18n();

  async function cancel(run: ModelRun) {
    try {
      onChanged(await cancelModelRun(run.id));
      toast.success(i18nT("Cancellation requested"));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : i18nT("Cancellation failed"));
    }
  }

  if (runs.length === 0) {
    return (
      <div className="border border-dashed p-6 text-center text-xs text-muted-foreground">
        {i18nT("No runs to show.")}
      </div>
    );
  }

  return (
    <div className="max-h-[360px] overflow-auto border">
      <table className="w-full table-fixed text-left text-xs" data-testid="model-runs-table">
        <thead className="sticky top-0 z-10 bg-background text-muted-foreground">
          <tr className="border-b">
            <th className="w-[14%] px-2 py-1.5 font-medium">{i18nT("Run")}</th>
            <th className="w-[15%] px-2 py-1.5 font-medium">{i18nT("State")}</th>
            <th className="w-[18%] px-2 py-1.5 font-medium">{i18nT("Progress")}</th>
            <th className="w-[25%] px-2 py-1.5 font-medium">{i18nT("Cost")}</th>
            <th className="w-[20%] px-2 py-1.5 font-medium">{i18nT("Output")}</th>
            <th className="w-[8%] px-2 py-1.5 font-medium" />
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const percent = runPercent(run);
            const detail = runDetailText(run);
            const effectiveCost = run.actual_cost_microusd ?? run.accrued_cost_microusd;
            return (
              <tr key={run.id} className="border-b align-top">
                <td className="px-2 py-2">
                  <span className="block font-medium capitalize">
                    {run.run_kind.replace("_", " ")}
                  </span>
                  <span className="font-mono text-caption text-muted-foreground">
                    {run.id.slice(0, 8)}
                  </span>
                </td>
                <td className="px-2 py-2">
                  <span className={`font-medium capitalize ${statusClass(run.status)}`}>
                    {run.status}
                  </span>
                  <span
                    className="block truncate text-caption text-muted-foreground"
                    data-testid="model-run-step"
                  >
                    {i18nT(runStepText(run))}
                  </span>
                </td>
                <td className="px-2 py-2">
                  {percent === null ? (
                    <span className="text-muted-foreground">—</span>
                  ) : (
                    <div className="flex items-center gap-2">
                      <div className="h-1.5 flex-1 overflow-hidden bg-muted">
                        <div className="h-full bg-primary" style={{ width: `${percent}%` }} />
                      </div>
                      <span>{Math.round(percent)}%</span>
                    </div>
                  )}
                  {detail && !run.terminal_error_message ? (
                    <span className="mt-1 block truncate text-caption text-muted-foreground" title={detail}>
                      {detail}
                    </span>
                  ) : null}
                  {run.terminal_error_message ? (
                    <details className="mt-1 text-destructive">
                      <summary className="cursor-pointer">{run.terminal_error_code}</summary>
                      <p className="max-h-24 overflow-auto whitespace-pre-wrap">
                        {run.terminal_error_message}
                      </p>
                    </details>
                  ) : null}
                </td>
                <td className="px-2 py-2">
                  <span className="block">
                    {run.actual_cost_microusd === null ? i18nT("Accrued") : i18nT("Billed")}: {formatMicroUsd(effectiveCost, run.cost_currency)}
                  </span>
                  <span className="block text-caption text-muted-foreground">
                    {i18nT("Reserved")}: {formatMicroUsd(run.reserved_cost_microusd, run.cost_currency)} · {run.cost_reconciliation_status}
                  </span>
                </td>
                <td className="px-2 py-2">
                  {run.output_datatable_id ? (
                    <Link
                      className="font-medium hover:underline"
                      to={`/projects/${projectId}/tables/${run.output_datatable_id}`}
                    >
                      {i18nT("Prediction table")}
                    </Link>
                  ) : run.output_model_version_id ? (
                    <span>{i18nT("Model version created")}</span>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </td>
                <td className="px-2 py-2 text-right">
                  {activeStatuses.has(run.status) && run.status !== "cancelling" ? (
                    <Button size="sm" variant="ghost" onClick={() => void cancel(run)}>
                      {i18nT("Cancel")}
                    </Button>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
