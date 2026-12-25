import { useEffect, useState } from "react";

import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";
import {
  getPipelineScheduleComputeEstimate,
  type PipelineScheduleComputeEstimate,
} from "@/modules/pipelines/pipelineScheduleComputeEstimateApi";

/** Settled state of one pipeline's estimate. A refetch after an edit keeps
 *  showing the last one until the new one arrives, so the label never blinks. */
type EstimateState =
  | { kind: "loaded"; definitionId: string; estimate: PipelineScheduleComputeEstimate }
  | { kind: "failed"; definitionId: string; message: string | null };

/** The estimated monthly compute of a pipeline's schedules, shown beside the
 *  switch that turns them on. Hidden when the pipeline has no schedule. */
export function WorkflowScheduleComputeEstimate({
  definitionId,
  definitionUpdatedAt,
}: {
  definitionId: string;
  /** Refetches after an edit, which can add or change schedules. */
  definitionUpdatedAt: string;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const [state, setState] = useState<EstimateState | null>(null);

  useEffect(() => {
    let cancelled = false;
    getPipelineScheduleComputeEstimate(definitionId).then(
      (estimate) => {
        if (!cancelled) setState({ kind: "loaded", definitionId, estimate });
      },
      (cause: unknown) => {
        if (cancelled) return;
        setState({
          kind: "failed",
          definitionId,
          message: cause instanceof Error && cause.message ? cause.message : null,
        });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [definitionId, definitionUpdatedAt]);

  // Another pipeline's estimate is never shown while this one loads.
  if (state === null || state.definitionId !== definitionId) return null;
  if (state.kind === "failed") {
    return (
      <EstimateLabel
        tooltip={state.message ?? i18nT("The compute estimate could not be loaded.")}
      >
        {i18nT("Estimate unavailable")}
      </EstimateLabel>
    );
  }
  const { estimate } = state;
  if (estimate.scheduled_runs_per_month <= 0) return null;

  const hours = (value: number) =>
    formatNumber(value, value < 1 ? { maximumSignificantDigits: 2 } : { maximumFractionDigits: 1 });
  const usd = (value: number) =>
    formatNumber(value, { style: "currency", currency: "USD", minimumFractionDigits: 2 });

  if (estimate.status === "not_run_yet") {
    return (
      <EstimateLabel
        tooltip={i18nT("Run this pipeline once to see its estimated monthly compute.")}
      >
        {i18nT("Estimate after the first run")}
      </EstimateLabel>
    );
  }
  if (estimate.status === "not_measured" || estimate.monthly_vcpu_hours === null) {
    return (
      <EstimateLabel
        tooltip={i18nT(
          "Recent runs have no metered compute yet. The estimate appears after the next run.",
        )}
      >
        {i18nT("Estimate after the next run")}
      </EstimateLabel>
    );
  }

  const monthlyHours = hours(estimate.monthly_vcpu_hours);
  const basis = i18nT(
    "Based on the average of the last {runs, plural, one {# run} other {# runs}} and {fires} scheduled runs a month.",
    {
      runs: estimate.runs_measured,
      fires: formatNumber(estimate.scheduled_runs_per_month, { maximumFractionDigits: 1 }),
    },
  );
  if (estimate.monthly_usd !== null) {
    const cost = usd(estimate.monthly_usd);
    return (
      <EstimateLabel
        tooltip={`${i18nT("About {hours} vCPU-hours a month, about {cost} at your rate.", {
          hours: monthlyHours,
          cost,
        })} ${basis}`}
      >
        {i18nT("About {cost} a month", { cost })}
      </EstimateLabel>
    );
  }
  return (
    <EstimateLabel
      tooltip={`${i18nT("About {hours} vCPU-hours a month.", { hours: monthlyHours })} ${basis}`}
    >
      {i18nT("About {hours} vCPU-hours a month", { hours: monthlyHours })}
    </EstimateLabel>
  );
}

function EstimateLabel({ tooltip, children }: { tooltip: string; children: string }) {
  return (
    <LightweightTooltip label={tooltip} className="min-w-0">
      <span
        tabIndex={0}
        className="max-w-[12rem] truncate whitespace-nowrap rounded-sm text-xs text-muted-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        {children}
      </span>
    </LightweightTooltip>
  );
}
