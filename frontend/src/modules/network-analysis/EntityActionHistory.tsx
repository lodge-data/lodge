import { useMemo, useState } from "react";
import { IconArrowsDiff, IconPlayerPlay } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { OperationRunSummary } from "@/modules/approvals/api";
import { runPersonName } from "@/modules/approvals/operationReview";
import { humanize } from "@/modules/operations/operationsRuntimeFormat";
import { fileViewHref } from "@/modules/research-agent/preview/filePreview";
import { worldSnapshotId } from "./entityActionHistoryModel";
import { spatialOutcomeReplay } from "./spatial/spatialOutcome";
import {
  comparableSpatialRuns,
  MAX_OPERATION_COMPARISON_ALTERNATIVES,
  spatialRunControllerLabel,
  toggleSpatialComparisonRun,
} from "./spatial/spatialOperationComparison";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function EntityActionHistory({
  runs,
  projectId,
  onCompareWorldSnapshot,
  onReplaySpatialOutcome,
  onCompareSpatialOutcomes,
}: {
  runs: readonly OperationRunSummary[];
  projectId: string;
  onCompareWorldSnapshot?: (snapshotId: string) => void;
  onReplaySpatialOutcome?: (run: OperationRunSummary) => void;
  onCompareSpatialOutcomes?: (runs: readonly OperationRunSummary[]) => void;
}) {
  const { t: i18nT } = useI18n();
  const [selectedRunIds, setSelectedRunIds] = useState<Set<string>>(
    () => new Set(),
  );
  const comparable = useMemo(
    () => (onCompareSpatialOutcomes ? comparableSpatialRuns(runs) : []),
    [onCompareSpatialOutcomes, runs],
  );
  const comparableIds = useMemo(
    () => new Set(comparable.map((run) => run.id)),
    [comparable],
  );
  const selectedRuns = comparable.filter((run) => selectedRunIds.has(run.id));

  const toggleComparisonRun = (run: OperationRunSummary) => {
    setSelectedRunIds((current) =>
      toggleSpatialComparisonRun(current, run, comparable),
    );
  };

  if (!runs.length) return null;
  return (
    <details className="mt-3 border-y border-border py-2 text-xs">
      <summary className="cursor-pointer font-medium text-muted-foreground">
        {i18nT("Recent outcomes ( {value0} )", { value0: runs.length })}
      </summary>
      {comparable.length >= 2 ? (
        <div className="mt-2 flex items-center justify-between gap-2 border-y border-border bg-muted/20 px-2 py-1">
          <span className="text-caption text-muted-foreground">
            {i18nT("Select 2–4 outcomes from one world")}
          </span>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            className="h-7 shrink-0 gap-1.5 px-2 text-xs"
            disabled={selectedRuns.length < 2}
            onClick={() => onCompareSpatialOutcomes?.(selectedRuns)}
          >
            <IconArrowsDiff className="size-3.5" />
            {i18nT("Compare {value0}", { value0: selectedRuns.length })}
          </Button>
        </div>
      ) : null}
      <ol className="mt-1 divide-y divide-border">
        {runs.slice(0, 8).map((run) => {
          const snapshotId = worldSnapshotId(run.result);
          const personName = runPersonName(run);
          const replay = spatialOutcomeReplay(run);
          const controllerLabel = replay
            ? spatialRunControllerLabel(run)
            : null;
          const label =
            run.operation_display_name ??
            run.operation_name ??
            defineSourceText("Operation");
          return (
            <li key={run.id} className="flex items-start gap-2 py-2 text-xs">
              {comparableIds.has(run.id) ? (
                <input
                  type="checkbox"
                  className="mt-1 size-3.5 shrink-0 accent-primary"
                  checked={selectedRunIds.has(run.id)}
                  disabled={
                    !selectedRunIds.has(run.id) &&
                    selectedRuns.length >= MAX_OPERATION_COMPARISON_ALTERNATIVES
                  }
                  aria-label={i18nT("Select {value0} for comparison", {
                    value0: label,
                  })}
                  onChange={() => toggleComparisonRun(run)}
                />
              ) : null}
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium text-foreground">
                  {label}
                </span>
                {controllerLabel ? (
                  <span className="block truncate text-caption text-muted-foreground">
                    {controllerLabel}
                  </span>
                ) : null}
                {run.error ? (
                  <span className="mt-0.5 block max-h-12 overflow-y-auto text-caption text-red-500">
                    {run.error}
                  </span>
                ) : null}
                <MediaComparisonOutcome run={run} projectId={projectId} />
              </span>
              {replay && onReplaySpatialOutcome ? (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      className="size-7 shrink-0"
                      aria-label={i18nT("Replay {value0} in Spatial view", {
                        value0: label,
                      })}
                      onClick={() => onReplaySpatialOutcome(run)}
                    >
                      <IconPlayerPlay className="size-4" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="left">
                    {i18nT("Replay simulated outcome")}
                  </TooltipContent>
                </Tooltip>
              ) : snapshotId && onCompareWorldSnapshot ? (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      className="size-7 shrink-0"
                      aria-label={i18nT(
                        "Compare {value0} with its input world",
                        { value0: label },
                      )}
                      onClick={() => onCompareWorldSnapshot(snapshotId)}
                    >
                      <IconArrowsDiff className="size-4" />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="left">
                    {i18nT("Compare with verified input world")}
                  </TooltipContent>
                </Tooltip>
              ) : null}
              <span className="shrink-0 pt-1 text-caption text-muted-foreground">
                {humanize(run.status)}
                {personName ? (
                  <span className="block text-caption">{personName}</span>
                ) : null}
              </span>
            </li>
          );
        })}
      </ol>
    </details>
  );
}

function MediaComparisonOutcome({
  run,
  projectId,
}: {
  run: OperationRunSummary;
  projectId: string;
}) {
  const { t: i18nT } = useI18n();
  const raw = run.result?.media_comparison;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const comparison = raw as Record<string, unknown>;
  const beforeId = asString(comparison.before_file_id);
  const afterId = asString(comparison.after_file_id);
  if (!beforeId || !afterId) return null;
  const regions = Array.isArray(comparison.evidence_regions)
    ? comparison.evidence_regions
    : [];
  const first = regions[0];
  const bbox =
    first && typeof first === "object" && !Array.isArray(first)
      ? (first as Record<string, unknown>).bbox_normalized
      : null;
  const coordinates =
    Array.isArray(bbox) &&
    bbox.length === 4 &&
    bbox.every((value) => typeof value === "number")
      ? (bbox as number[])
      : null;
  return (
    <div className="mt-2 max-w-sm">
      <div className="grid grid-cols-2 gap-1">
        <OutcomeImage
          label={defineSourceText("Before")}
          href={fileViewHref(projectId, beforeId)}
        />
        <OutcomeImage
          label={defineSourceText("After")}
          href={fileViewHref(projectId, afterId)}
          bbox={coordinates}
        />
      </div>
      <div className="mt-1 text-caption text-muted-foreground">
        {comparison.change_detected === true
          ? i18nT("{value0} of pixels changed", {
              value0: formatPercent(comparison.changed_pixel_ratio),
            })
          : i18nT("No visual change detected")}
      </div>
    </div>
  );
}

function OutcomeImage({
  label,
  href,
  bbox,
}: {
  label: string;
  href: string;
  bbox?: number[] | null;
}) {
  const { t: i18nT } = useI18n();
  return (
    <figure className="relative overflow-hidden border border-border bg-black">
      <img
        src={href}
        alt={i18nT("{value0} comparison capture", { value0: label })}
        className="aspect-video w-full object-cover"
      />
      {bbox ? (
        <span
          aria-label={i18nT("Detected change region")}
          className="absolute border-2 border-red-500 bg-red-500/10"
          style={{
            left: `${bbox[0] * 100}%`,
            top: `${bbox[1] * 100}%`,
            width: `${(bbox[2] - bbox[0]) * 100}%`,
            height: `${(bbox[3] - bbox[1]) * 100}%`,
          }}
        />
      ) : null}
      <figcaption className="absolute left-1 top-1 bg-black/75 px-1 text-[9px] text-white">
        {label}
      </figcaption>
    </figure>
  );
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

function formatPercent(value: unknown): string {
  return typeof value === "number"
    ? `${(value * 100).toFixed(1)}%`
    : "An unknown portion";
}
