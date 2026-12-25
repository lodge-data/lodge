import { ModelDeploymentStatus } from "./ModelDeploymentStatus";
import { useI18n } from "@/lib/i18n";
import type {
  ModelComputeCapacity,
  ModelDeployment,
  ModelRun,
  ModelServingCapacity,
} from "./api";
import {
  deploymentCost,
  deploymentHardware,
  deploymentPresentationMessages,
} from "./deploymentPresentation";
import { formatMicroUsd } from "./format";

interface Props {
  compute: ModelComputeCapacity | null;
  serving: ModelServingCapacity | null;
  runs: ModelRun[];
  deployments: ModelDeployment[];
  computeError?: string;
  servingError?: string;
}

export function ModelObservabilityWorkbench({
  compute,
  serving,
  runs,
  deployments,
  computeError,
  servingError,
}: Props) {
  const { t: i18nT } = useI18n();
  const presentationMessages = deploymentPresentationMessages(i18nT);
  return (
    <div className="h-full min-h-0 overflow-auto p-3">
      <div className="grid grid-cols-2 border text-xs lg:grid-cols-4">
        <Fact
          label={i18nT("Training committed")}
          value={
            compute ? formatMicroUsd(compute.monthly_committed_microusd) : "—"
          }
        />
        <Fact
          label={i18nT("Training remaining")}
          value={
            compute
              ? formatMicroUsd(compute.monthly_remaining_microusd)
              : i18nT("Not configured")
          }
        />
        <Fact
          label={i18nT("Serving committed")}
          value={
            serving ? formatMicroUsd(serving.monthly_committed_microusd) : "—"
          }
        />
        <Fact
          label={i18nT("Requests today")}
          value={
            serving
              ? `${serving.requests_today} / ${serving.max_requests_per_day}`
              : "—"
          }
        />
      </div>
      {computeError || servingError ? (
        <p className="border-x border-b px-2 py-2 text-xs text-amber-700 dark:text-amber-300">
          {computeError || servingError}
        </p>
      ) : null}
      <section className="mt-4">
        <h3 className="mb-1 text-xs font-semibold">
          {i18nT("Run telemetry and logs")}
        </h3>
        {runs.length === 0 ? (
          <p className="border-y py-3 text-xs text-muted-foreground">
            {i18nT("No runs recorded.")}
          </p>
        ) : (
          <table className="w-full table-fixed text-left text-xs">
            <thead className="text-muted-foreground">
              <tr className="border-b">
                <th className="w-[14%] px-2 py-1.5">{i18nT("Type")}</th>
                <th className="w-[18%] px-2 py-1.5">{i18nT("Status")}</th>
                <th className="w-[20%] px-2 py-1.5">{i18nT("Phase")}</th>
                <th className="w-[18%] px-2 py-1.5">{i18nT("Cost")}</th>
                <th className="w-[30%] px-2 py-1.5">{i18nT("Provider job")}</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id} className="border-b">
                  <td className="px-2 py-2 capitalize">
                    {run.run_kind.replace("_", " ")}
                  </td>
                  <td className="px-2 py-2 capitalize">{run.status}</td>
                  <td className="truncate px-2 py-2">{run.phase}</td>
                  <td className="px-2 py-2">
                    {formatMicroUsd(
                      run.actual_cost_microusd ?? run.accrued_cost_microusd,
                    )}
                  </td>
                  <td className="truncate px-2 py-2 font-mono text-muted-foreground">
                    {run.provider_job_id ?? run.terminal_error_code ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <section className="mt-4">
        <h3 className="mb-1 text-xs font-semibold">
          {i18nT("Deployment telemetry")}
        </h3>
        {deployments.length === 0 ? (
          <p className="border-y py-3 text-xs text-muted-foreground">
            {i18nT("No deployments recorded.")}
          </p>
        ) : (
          <table className="w-full table-fixed text-left text-xs">
            <thead className="text-muted-foreground">
              <tr className="border-b">
                <th className="w-[13%] px-2 py-1.5">{i18nT("Channel")}</th>
                <th className="w-[13%] px-2 py-1.5">{i18nT("Status")}</th>
                <th className="w-[30%] px-2 py-1.5">{i18nT("Hardware")}</th>
                <th className="w-[20%] px-2 py-1.5">
                  {i18nT("Region / scale")}
                </th>
                <th className="w-[24%] px-2 py-1.5">{i18nT("Cost")}</th>
              </tr>
            </thead>
            <tbody>
              {deployments.map((row) => {
                const hardware = deploymentHardware(
                  row,
                  serving?.profiles ?? [],
                  presentationMessages,
                );
                const cost = deploymentCost(row, presentationMessages);
                return (
                  <tr key={row.id} className="border-b align-top">
                    <td className="px-2 py-2">{row.channel}</td>
                    <td className="px-2 py-2"><ModelDeploymentStatus deployment={row} /></td>
                    <td className="px-2 py-2">
                      <span className="block truncate font-medium">
                        {hardware.primary}
                      </span>
                      <span className="block truncate text-caption text-muted-foreground">
                        {hardware.secondary}
                      </span>
                    </td>
                    <td className="px-2 py-2">
                      <span className="block">{row.region}</span>
                      <span className="block text-caption text-muted-foreground">
                        {i18nT("{value0}–{value1} replicas", {
                          value0: row.min_replicas,
                          value1: row.max_replicas,
                        })}
                      </span>
                    </td>
                    <td className="px-2 py-2">
                      <span className="block font-medium">{cost.primary}</span>
                      <span className="block text-caption text-muted-foreground">
                        {cost.secondary}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="border-r px-2 py-2 last:border-r-0">
      <span className="block text-caption text-muted-foreground">
        {label}
      </span>
      <strong>{value}</strong>
    </div>
  );
}
