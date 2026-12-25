import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import type { ModelAsset } from "./api";
import { formatMicroUsd } from "./format";
import {
  updateModelRuntimeDefaults,
  type ModelRuntimeCatalog,
  type ModelRuntimeOption,
} from "./runtimeApi";

interface Props {
  model: ModelAsset;
  catalog: ModelRuntimeCatalog;
  onSaved: () => Promise<void>;
}

function runtimeRate(
  runtime: ModelRuntimeOption,
  suffix: string,
  unavailable: string,
): string {
  if (runtime.estimated_hourly_rate_microusd === null) return unavailable;
  return `${formatMicroUsd(runtime.estimated_hourly_rate_microusd)}${suffix}`;
}

function hardware(runtime: ModelRuntimeOption, cpuLabel: string): string {
  const accelerator = runtime.accelerator_name
    ? `${runtime.accelerator_count}× ${runtime.accelerator_name}`
    : cpuLabel;
  const memory = runtime.memory_mib
    ? ` · ${Math.round(runtime.memory_mib / 1024)} GiB`
    : "";
  return `${accelerator} · ${runtime.cpu_cores} vCPU${memory}`;
}

function defaultScopeLabel(
  scope: ModelRuntimeOption["default_scope"],
  labels: { model: string; project: string; tenant: string; default: string },
): string {
  if (!scope) return "";
  const label =
    scope === "model"
      ? labels.model
      : scope === "project"
        ? labels.project
        : labels.tenant;
  return `${label} · ${labels.default}`;
}

function rateSourceLabel(
  source: string | null,
  azureEstimate: string,
  configuredEstimate: string,
  unavailable: string,
): string {
  if (source === "azure_public_payg_estimate") return azureEstimate;
  if (source === "tenant configured estimate") return configuredEstimate;
  return source ?? unavailable;
}

export function ModelRuntimeLibrary({ model, catalog, onSaved }: Props) {
  const { t: i18nT } = useI18n();
  const jobs = useMemo(
    () => catalog.runtimes.filter((runtime) => runtime.workload === "job"),
    [catalog.runtimes],
  );
  const online = useMemo(
    () =>
      catalog.runtimes.filter(
        (runtime) => runtime.workload === "online_inference",
      ),
    [catalog.runtimes],
  );
  const [jobId, setJobId] = useState(catalog.defaults.compute_profile_id ?? "");
  const [onlineId, setOnlineId] = useState(
    catalog.defaults.serving_profile_id ?? "",
  );
  const [scope, setScope] = useState<"model" | "project">("model");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setJobId(catalog.defaults.compute_profile_id ?? "");
    setOnlineId(catalog.defaults.serving_profile_id ?? "");
  }, [catalog.defaults]);

  async function save() {
    if (!jobId && !onlineId) return;
    setSaving(true);
    try {
      await updateModelRuntimeDefaults(model.project_id, {
        model_id: scope === "model" ? model.id : undefined,
        compute_profile_id: jobId || undefined,
        serving_profile_id: onlineId || undefined,
      });
      await onSaved();
      toast.success(
        scope === "model"
          ? i18nT("Model runtime defaults saved")
          : i18nT("Project runtime defaults saved"),
      );
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to save runtime defaults"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      className="flex h-full min-h-0 flex-col"
      data-testid="model-runtime-library"
    >
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2 text-xs">
        <strong className="mr-auto">{i18nT("Runtime library")}</strong>
        <select
          className="h-7 border bg-background px-2"
          aria-label={i18nT("Default scope")}
          value={scope}
          onChange={(event) =>
            setScope(event.target.value as "model" | "project")
          }
        >
          <option value="model">{i18nT("Default for this model")}</option>
          <option value="project">{i18nT("Default for this project")}</option>
        </select>
        <Button
          size="sm"
          className="h-7"
          disabled={saving || (!jobId && !onlineId)}
          onClick={() => void save()}
        >
          {saving ? i18nT("Saving…") : i18nT("Save defaults")}
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <RuntimeTable
          title={i18nT("Training and batch inference")}
          description={i18nT(
            "Ephemeral Azure ML jobs. Compute is released when the run ends.",
          )}
          runtimes={jobs}
          selectedId={jobId}
          onSelect={setJobId}
          rateSuffix={i18nT("/instance hour")}
        />
        <RuntimeTable
          title={i18nT("Online inference")}
          description={i18nT(
            "Scale-to-zero endpoints. Charges accrue only while replicas are active.",
          )}
          runtimes={online}
          selectedId={onlineId}
          onSelect={setOnlineId}
          rateSuffix={i18nT("/active replica hour")}
        />
      </div>
    </div>
  );
}

function RuntimeTable({
  title,
  description,
  runtimes,
  selectedId,
  onSelect,
  rateSuffix,
}: {
  title: string;
  description: string;
  runtimes: ModelRuntimeOption[];
  selectedId: string;
  onSelect: (id: string) => void;
  rateSuffix: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <section className="border-b">
      <div className="px-2 py-2 text-xs">
        <strong>{title}</strong>
        <span className="ml-2 text-muted-foreground">{description}</span>
      </div>
      <table className="w-full table-fixed text-left text-xs">
        <thead className="border-y bg-muted/20 text-muted-foreground">
          <tr>
            <th className="w-10 px-2 py-1" aria-label={i18nT("Selected")} />
            <th className="w-[30%] px-2 py-1 font-medium">
              {i18nT("Runtime")}
            </th>
            <th className="w-[28%] px-2 py-1 font-medium">
              {i18nT("Hardware")}
            </th>
            <th className="w-[24%] px-2 py-1 font-medium">
              {i18nT("Estimated rate")}
            </th>
            <th className="w-[18%] px-2 py-1 font-medium">
              {i18nT("Availability")}
            </th>
          </tr>
        </thead>
        <tbody>
          {runtimes.map((runtime) => (
            <tr
              key={runtime.id}
              className={
                runtime.compatible
                  ? "border-b"
                  : "border-b text-muted-foreground"
              }
            >
              <td className="px-2 py-2">
                <input
                  type="radio"
                  aria-label={i18nT("Select {value0}", {
                    value0: runtime.display_name,
                  })}
                  checked={selectedId === runtime.id}
                  disabled={!runtime.compatible}
                  onChange={() => onSelect(runtime.id)}
                />
              </td>
              <td className="truncate px-2 py-2">
                <span className="block truncate font-medium">
                  {runtime.display_name}
                </span>
                <span className="block truncate text-caption text-muted-foreground">
                  {runtime.region}
                  {runtime.default_scope
                    ? ` · ${defaultScopeLabel(runtime.default_scope, {
                        model: i18nT("Model"),
                        project: i18nT("Project"),
                        tenant: i18nT("Tenant"),
                        default: i18nT("Default"),
                      })}`
                    : ""}
                </span>
              </td>
              <td className="truncate px-2 py-2">
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span className="block truncate">
                      {hardware(runtime, i18nT("CPU"))}
                    </span>
                  </TooltipTrigger>
                  <TooltipContent>
                    {hardware(runtime, i18nT("CPU"))}
                  </TooltipContent>
                </Tooltip>
              </td>
              <td className="px-2 py-2">
                <span className="block">
                  {runtimeRate(runtime, rateSuffix, i18nT("Rate unavailable"))}
                </span>
                <span className="block truncate text-caption text-muted-foreground">
                  {rateSourceLabel(
                    runtime.rate_source,
                    i18nT("Azure public estimate"),
                    i18nT("Configured estimate"),
                    i18nT("No rate source"),
                  )}
                </span>
              </td>
              <td className="px-2 py-2">
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span
                      className={
                        runtime.compatible
                          ? "text-emerald-600"
                          : "text-muted-foreground"
                      }
                    >
                      {!runtime.compatible
                        ? i18nT("Incompatible")
                        : runtime.availability === "checked_at_launch"
                          ? i18nT("Checked at launch")
                          : i18nT("Available")}
                    </span>
                  </TooltipTrigger>
                  <TooltipContent>
                    {runtime.compatible
                      ? runtime.availability_detail
                      : runtime.compatibility_detail}
                  </TooltipContent>
                </Tooltip>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {runtimes.length === 0 ? (
        <p className="px-2 py-4 text-center text-xs text-muted-foreground">
          {i18nT("No policy-approved runtimes are available.")}
        </p>
      ) : null}
    </section>
  );
}
