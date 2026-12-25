import { useCallback, useMemo, useState } from "react";
import {
  IconArrowLeft,
  IconLoader2,
  IconPlayerPlay,
  IconPlayerTrackNext,
  IconTopologyStar3,
} from "@tabler/icons-react";

import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { cn } from "@/lib/utils";
import { getActiveLocale, useI18n } from "@/lib/i18n";

import {
  RUN_TERMINAL_STATUSES,
  type ManagedPipelineDefinition,
  type ManagedPipelineRunNodeRead,
  type ManagedPipelineRunRead,
} from "./api";
import {
  durationSeconds,
  formatElapsed,
  formatSecondsShort,
} from "./pipelineRunUi";
import {
  compareStepWithPrevious,
  firstFailedStep,
  previousSuccessfulRun,
  stepTimelineBar,
  stepVolume,
  stepsInRunOrder,
  type StepComparison,
  type StepVolume,
  type TimelineBar,
} from "./pipelineRunHistoryModel";
import { RunVersionLabel } from "./PipelineRunFacts";
import { useRunTriggerLabel, type PersonName } from "./useRunTriggerLabel";
import { RUN_EVENT_LIMIT, useRunEvents } from "./useRunEvents";
import { safeErrorMessage } from "@/lib/errorDisplay";
import { PipelineRunEventLog } from "./PipelineRunEventLog";
import { ConnectorWritebackReview } from "./inspectors/ConnectorWritebackReview";
import { InspectorStatusPill } from "./inspectors/Inspector";
import { RunNodeActivityDetails } from "./inspectors/RunNodeActivityDetails";
import { RunNodeFailureDetails } from "./inspectors/RunNodeFailureDetails";
import { withheldRunText } from "./runWithheldText";

/** Step table columns; the volume and comparison columns appear from sm up. */
const STEP_GRID =
  "grid min-w-0 grid-cols-[minmax(0,1.4fr)_auto_minmax(4rem,2fr)_auto] items-center gap-3 px-3 py-1.5 sm:grid-cols-[minmax(0,1.4fr)_auto_minmax(4rem,2fr)_auto_auto_auto]";

export interface PipelineRunDetailProps {
  run: ManagedPipelineRunRead;
  /** The History list, newest first; the last success before this run is compared. */
  runs: ManagedPipelineRunRead[];
  definition: ManagedPipelineDefinition;
  personName: PersonName;
  branchName: string;
  starting: boolean;
  onBack: () => void;
  onShowOnCanvas: () => void;
  onRerun: () => void;
  onRerunFrom: (nodeKey: string) => void;
}

export function PipelineRunDetail({
  run,
  runs,
  definition,
  personName,
  branchName,
  starting,
  onBack,
  onShowOnCanvas,
  onRerun,
  onRerunFrom,
}: PipelineRunDetailProps) {
  const { t: i18nT } = useI18n();
  const triggerLabel = useRunTriggerLabel(definition, personName);
  const runEvents = useRunEvents(run.id, {
    terminal: RUN_TERMINAL_STATUSES.has(run.status),
    limit: RUN_EVENT_LIMIT,
    intervalMs: 1500,
  });
  const steps = useMemo(() => stepsInRunOrder(run), [run]);
  const previousRun = useMemo(() => previousSuccessfulRun(runs, run), [runs, run]);
  const failedStep = useMemo(() => firstFailedStep(run), [run]);
  const [pickedStepKey, setPickedStepKey] = useState<string | null>(null);
  const selectedStep =
    steps.find((step) => step.node_key === pickedStepKey) ??
    failedStep ??
    steps[0] ??
    null;
  const nameByKey = useMemo(
    () => new Map(definition.nodes.map((node) => [node.node_key, node.display_name])),
    [definition.nodes],
  );
  const stepName = useCallback(
    (nodeKey: string) => nameByKey.get(nodeKey) ?? nodeKey,
    [nameByKey],
  );
  const rerunTarget = failedStep
    ? definition.nodes.find(
        (node) => node.node_key === failedStep.node_key && node.enabled,
      )
    : undefined;
  const outdated = run.definition_version < definition.active_version;
  const now = Date.now();

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <CompactIconButton label={i18nT("Back to history")} onClick={onBack}>
          <IconArrowLeft className="h-4 w-4" />
        </CompactIconButton>
        <InspectorStatusPill status={run.status} />
        <strong className="text-sm">
          {run.started_at
            ? new Date(run.started_at).toLocaleString(getActiveLocale())
            : i18nT("(not started)")}
        </strong>
        <span className="text-sm text-muted-foreground">
          {formatElapsed(run.started_at, run.completed_at) ?? "-"}
        </span>
        <span className="font-mono text-xs text-muted-foreground">
          {run.id.slice(0, 8)}
        </span>
        <div className="ml-auto flex items-center gap-1">
          <CompactIconButton
            label={i18nT("Show this run on the canvas")}
            onClick={onShowOnCanvas}
          >
            <IconTopologyStar3 className="h-4 w-4" />
          </CompactIconButton>
          {rerunTarget && (
            <CompactIconButton
              label={i18nT("Run again from the failed step")}
              tooltip={i18nT(
                "Run {value0} and everything after it again, using the current version",
                { value0: rerunTarget.display_name },
              )}
              variant="outline"
              disabled={starting}
              onClick={() => onRerunFrom(rerunTarget.node_key)}
            >
              <IconPlayerTrackNext className="h-4 w-4" />
            </CompactIconButton>
          )}
          <CompactIconButton
            label={i18nT("Run again")}
            tooltip={
              outdated
                ? i18nT(
                    "Run the whole pipeline again. It uses the current version (v{value0}), not v{value1}.",
                    {
                      value0: definition.active_version,
                      value1: run.definition_version,
                    },
                  )
                : i18nT("Run the whole pipeline again")
            }
            variant="outline"
            disabled={starting}
            onClick={onRerun}
          >
            {starting ? (
              <IconLoader2 className="h-4 w-4 animate-spin" />
            ) : (
              <IconPlayerPlay className="h-4 w-4" />
            )}
          </CompactIconButton>
        </div>
      </div>

      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-xs">
        <dt className="text-muted-foreground">{i18nT("Started by")}</dt>
        <dd className="min-w-0 break-words">{triggerLabel(run)}</dd>
        <dt className="text-muted-foreground">{i18nT("Version")}</dt>
        <dd>
          <RunVersionLabel run={run} activeVersion={definition.active_version} />
        </dd>
        <dt className="text-muted-foreground">{i18nT("Branch")}</dt>
        <dd className="min-w-0 break-words">{branchName}</dd>
        <dt className="text-muted-foreground">{i18nT("Compared with")}</dt>
        <dd className="min-w-0">
          {previousRun ? (
            <>
              {i18nT("the last successful run, {value0}", {
                value0: new Date(
                  previousRun.started_at ?? previousRun.created_at,
                ).toLocaleString(getActiveLocale()),
              })}{" "}
              <span className="font-mono text-muted-foreground">
                {previousRun.id.slice(0, 8)}
              </span>
            </>
          ) : (
            <span className="text-muted-foreground">
              {i18nT("No earlier successful run to compare with")}
            </span>
          )}
        </dd>
      </dl>

      {run.details_loaded === false && !run.content_withheld && (
        <div className="text-xs text-muted-foreground">
          {i18nT("Loading run details...")}
        </div>
      )}
      {run.content_withheld && (
        <div className="rounded border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
          {withheldRunText(run.content_withheld_reason)}
        </div>
      )}
      {/* Server-written failure text: shown as written, never through the
          translator. The API has already replaced any raw internals. */}
      {run.terminal_error_summary && (
        <div
          role="alert"
          className="whitespace-pre-wrap break-words rounded border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-950 dark:text-red-100"
        >
          {safeErrorMessage(run.terminal_error_summary)}
        </div>
      )}

      <section aria-label={i18nT("Steps")} className="min-w-0 rounded border">
        <div
          className={cn(
            STEP_GRID,
            "border-b bg-muted/30 text-caption font-medium text-muted-foreground",
          )}
        >
          <span>{i18nT("Step")}</span>
          <span>{i18nT("Status")}</span>
          <span>{i18nT("Timeline")}</span>
          <span className="text-right">{i18nT("Time")}</span>
          <span className="hidden text-right sm:block">{i18nT("Handled")}</span>
          <span className="hidden text-right sm:block">
            {i18nT("vs. last success")}
          </span>
        </div>
        {steps.length === 0 ? (
          <div className="px-3 py-3 text-xs text-muted-foreground">
            {i18nT("This run has no recorded steps.")}
          </div>
        ) : (
          <ul>
            {steps.map((step) => (
              <StepRow
                key={step.id}
                step={step}
                name={stepName(step.node_key)}
                selected={selectedStep?.id === step.id}
                bar={stepTimelineBar(run, step, now)}
                comparison={compareStepWithPrevious(step, previousRun)}
                onSelect={() => setPickedStepKey(step.node_key)}
              />
            ))}
          </ul>
        )}
      </section>

      {selectedStep && (
        <section
          aria-label={i18nT("Step details")}
          className="min-w-0 rounded border px-3 py-2"
        >
          <div className="flex min-w-0 items-center gap-2 text-sm">
            <strong className="truncate">{stepName(selectedStep.node_key)}</strong>
            <InspectorStatusPill status={selectedStep.status} />
            {selectedStep.attempt_count > 1 && (
              <span className="text-xs text-muted-foreground">
                {i18nT("{count, plural, one {# attempt} other {# attempts}}", {
                  count: selectedStep.attempt_count,
                })}
              </span>
            )}
          </div>
          <RunNodeFailureDetails runNode={selectedStep} />
          {selectedStep.node_type === "connector_write" && (
            <ConnectorWritebackReview
              runId={selectedStep.run_id}
              runNodeId={selectedStep.id}
            />
          )}
          <RunNodeActivityDetails
            key={selectedStep.id}
            runNode={selectedStep}
            projectId={definition.project_id}
            defaultOpen
            runEvents={runEvents}
          />
        </section>
      )}

      <PipelineRunEventLog runEvents={runEvents} stepName={stepName} />
    </div>
  );
}

function StepRow({
  step,
  name,
  selected,
  bar,
  comparison,
  onSelect,
}: {
  step: ManagedPipelineRunNodeRead;
  name: string;
  selected: boolean;
  bar: TimelineBar | null;
  comparison: StepComparison | null;
  onSelect: () => void;
}) {
  const seconds = durationSeconds(step);
  const volume = stepVolume(step);
  return (
    <li>
      <button
        type="button"
        aria-pressed={selected}
        onClick={onSelect}
        className={cn(
          STEP_GRID,
          "w-full border-b text-left text-xs last:border-b-0 hover:bg-surface-hover",
          selected && "bg-surface-hover",
        )}
      >
        <span className="truncate font-medium">{name}</span>
        <InspectorStatusPill status={step.status} />
        <span className="relative h-2.5 rounded-sm bg-muted">
          {bar && (
            <span
              className={cn(
                "absolute inset-y-0 rounded-sm",
                step.status === "failed" || step.status === "blocked"
                  ? "bg-red-500"
                  : step.status === "running"
                    ? "bg-amber-500"
                    : "bg-emerald-500",
              )}
              style={{
                left: `${bar.offset * 100}%`,
                width: `max(2px, ${bar.width * 100}%)`,
              }}
            />
          )}
        </span>
        <span className="text-right tabular-nums text-muted-foreground">
          {seconds === null ? "-" : formatSecondsShort(seconds)}
        </span>
        <span className="hidden text-right tabular-nums sm:block">
          {volume ? <VolumeText volume={volume} /> : "-"}
        </span>
        <span className="hidden text-right tabular-nums sm:block">
          <ComparisonText comparison={comparison} />
        </span>
      </button>
    </li>
  );
}

function VolumeText({ volume }: { volume: StepVolume }) {
  const { t: i18nT } = useI18n();
  const value = volume.value.toLocaleString(getActiveLocale());
  switch (volume.unit) {
    case "rows":
      return <>{i18nT("{value0} rows", { value0: value })}</>;
    case "files":
      return <>{i18nT("{value0} files", { value0: value })}</>;
    case "records":
      return <>{i18nT("{value0} records", { value0: value })}</>;
  }
}

function ComparisonText({ comparison }: { comparison: StepComparison | null }) {
  const { t: i18nT } = useI18n();
  if (comparison?.kind === "new") {
    return <span className="text-muted-foreground">{i18nT("new step")}</span>;
  }
  if (!comparison || comparison.delta === null) {
    return <span className="text-muted-foreground">-</span>;
  }
  if (comparison.delta === 0) {
    return <span className="text-muted-foreground">{i18nT("same")}</span>;
  }
  const magnitude = Math.abs(comparison.delta).toLocaleString(getActiveLocale());
  return (
    <span
      className={
        comparison.delta < 0
          ? "text-amber-700 dark:text-amber-300"
          : "text-emerald-700 dark:text-emerald-300"
      }
    >
      {comparison.delta < 0 ? `-${magnitude}` : `+${magnitude}`}
    </span>
  );
}
