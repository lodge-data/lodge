import { IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineText, useI18n, type I18nContextValue } from "@/lib/i18n";

import {
  operationAlternativeLabel,
  SPATIAL_ALTERNATIVE_COLORS,
  type SpatialOperationAlternative,
  type SpatialOperationComparison,
} from "./spatialOperationComparison";

const CONTROLLED_INPUTS_MATCH = defineText("Controlled inputs match");
const EXPERIMENTAL_INPUTS_DIFFER = defineText("Experimental inputs differ");
const CONTROL_EVIDENCE_INCOMPLETE = defineText("Control evidence incomplete");
const LEARNED_POLICY_LABEL = defineText("{value0} v{value1} · learned policy");
const CONTROLLER_PROVENANCE_UNAVAILABLE = defineText(
  "Controller provenance unavailable",
);
const FAILED_LABEL = defineText("Failed");
const PASSED_LABEL = defineText("Passed");
const COMPLETED_LABEL = defineText("Completed");

export function SpatialOperationComparisonPanel({
  comparison,
  activeRunId,
  onSelect,
  onClose,
}: {
  comparison: SpatialOperationComparison;
  activeRunId: string | null;
  onSelect: (runId: string) => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <section
      aria-label={i18nT("Alternate future comparison")}
      className="absolute right-12 top-12 z-20 max-h-[min(24rem,calc(100%-8rem))] max-w-[min(42rem,calc(100%-4rem))] overflow-auto border border-white/15 bg-zinc-950/95 text-caption text-zinc-200 shadow-xl"
    >
      <header className="sticky top-0 z-10 flex items-center gap-2 border-b border-white/10 bg-zinc-950 px-2 py-1.5">
        <div className="min-w-0 flex-1">
          <div className="truncate font-medium">
            {i18nT("Alternate futures")}
            <span className="ml-1.5 font-normal text-zinc-500">
              {i18nT("{value0} outcomes", {
                value0: comparison.alternatives.length,
              })}
            </span>
          </div>
          <div
            className="truncate text-caption text-zinc-500"
            title={comparison.world_snapshot.sha256}
          >
            {i18nT("Same verified world · {value0}…", {
              value0: comparison.world_snapshot.sha256.slice(0, 12),
            })}
          </div>
          <div
            className={`truncate text-caption ${controlAuditTone(comparison)}`}
          >
            {controlAuditLabel(comparison, i18nT)}
          </div>
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="size-7 shrink-0 text-zinc-300 hover:bg-white/10 hover:text-white"
              aria-label={i18nT("Close alternate future comparison")}
              onClick={onClose}
            >
              <IconX className="size-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left">
            {i18nT("Close comparison")}
          </TooltipContent>
        </Tooltip>
      </header>
      <table className="min-w-full border-collapse text-left">
        <thead className="sticky top-[3.125rem] z-[5] bg-zinc-950 text-caption uppercase tracking-wide text-zinc-500">
          <tr>
            <th className="px-2 py-1.5 font-medium">{i18nT("Outcome")}</th>
            {comparison.shared_metrics.map((metric) => (
              <th
                key={metric.name}
                className="whitespace-nowrap px-2 py-1.5 text-right font-medium"
              >
                {metric.display_name}
                <span className="ml-1 normal-case text-zinc-600">
                  {metric.unit}
                </span>
              </th>
            ))}
            <th className="px-2 py-1.5 text-right font-medium">
              {i18nT("Result")}
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/10">
          {comparison.alternatives.map((alternative, index) => (
            <AlternativeRow
              key={alternative.operation_run_id}
              alternative={alternative}
              color={SPATIAL_ALTERNATIVE_COLORS[index]!}
              metrics={comparison.shared_metrics.map((metric) => metric.name)}
              active={alternative.operation_run_id === activeRunId}
              onSelect={() => onSelect(alternative.operation_run_id)}
            />
          ))}
        </tbody>
      </table>
    </section>
  );
}

function controlAuditLabel(
  comparison: SpatialOperationComparison,
  translate: I18nContextValue["t"],
): string {
  if (comparison.control_audit.status === "identical") {
    return translate(CONTROLLED_INPUTS_MATCH);
  }
  if (comparison.control_audit.status === "different") {
    return translate(EXPERIMENTAL_INPUTS_DIFFER);
  }
  return translate(CONTROL_EVIDENCE_INCOMPLETE);
}

function controlAuditTone(comparison: SpatialOperationComparison): string {
  return comparison.control_audit.controlled
    ? "text-emerald-400"
    : "text-amber-300";
}

function AlternativeRow({
  alternative,
  color,
  metrics,
  active,
  onSelect,
}: {
  alternative: SpatialOperationAlternative;
  color: string;
  metrics: readonly string[];
  active: boolean;
  onSelect: () => void;
}) {
  const { t: i18nT } = useI18n();
  const metricByName = new Map(
    alternative.metrics.map((metric) => [metric.name, metric]),
  );
  return (
    <tr className={active ? "bg-white/10" : "hover:bg-white/5"}>
      <td className="min-w-44 px-2 py-1.5">
        <button
          type="button"
          className="flex w-full min-w-0 items-start gap-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400"
          aria-pressed={active}
          onClick={onSelect}
        >
          <span
            className="mt-1 h-2.5 w-0.5 shrink-0"
            style={{ backgroundColor: color }}
          />
          <span className="min-w-0">
            <span className="block truncate font-medium text-zinc-100">
              {operationAlternativeLabel(alternative)}
            </span>
            <span className="block truncate text-caption text-zinc-500">
              {controllerLabel(alternative, i18nT)}
            </span>
          </span>
        </button>
      </td>
      {metrics.map((name) => {
        const metric = metricByName.get(name);
        return (
          <td
            key={name}
            className={
              "whitespace-nowrap px-2 py-1.5 text-right tabular-nums " +
              (metric?.passed === false ? "text-red-300" : "text-zinc-300")
            }
          >
            {metric ? formatMetric(metric.value) : "—"}
          </td>
        );
      })}
      <td
        className={`whitespace-nowrap px-2 py-1.5 text-right ${resultTone(alternative)}`}
      >
        {resultLabel(alternative, i18nT)}
      </td>
    </tr>
  );
}

function controllerLabel(
  alternative: SpatialOperationAlternative,
  translate: I18nContextValue["t"],
): string {
  if (alternative.policy) {
    return translate(LEARNED_POLICY_LABEL, {
      value0: alternative.policy.name,
      value1: alternative.policy.version,
    });
  }
  if (alternative.controller) {
    return alternative.controller.version
      ? `${alternative.controller.name} · ${alternative.controller.version}`
      : alternative.controller.name;
  }
  return translate(CONTROLLER_PROVENANCE_UNAVAILABLE);
}

function resultLabel(
  alternative: SpatialOperationAlternative,
  translate: I18nContextValue["t"],
): string {
  if (
    alternative.status === "failed" ||
    alternative.metric_evaluation_status === "failed"
  ) {
    return translate(FAILED_LABEL);
  }
  return alternative.metric_evaluation_status === "passed"
    ? translate(PASSED_LABEL)
    : translate(COMPLETED_LABEL);
}

function resultTone(alternative: SpatialOperationAlternative): string {
  return alternative.status === "failed" ||
    alternative.metric_evaluation_status === "failed"
    ? "text-red-300"
    : "text-emerald-300";
}

function formatMetric(value: number): string {
  if (Math.abs(value) >= 100) return value.toFixed(0);
  if (Math.abs(value) >= 10) return value.toFixed(1);
  return value.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
}
