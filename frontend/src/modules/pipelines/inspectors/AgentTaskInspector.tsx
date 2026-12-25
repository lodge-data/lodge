import { AgentTaskLogo } from "@/modules/pipelines/pipelineStepLogos";
import { useMemo } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  IconAlertTriangle,
  IconClock,
  IconLoader2,
  IconSquare,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  ActivityWorkBadges,
  AgentActivityEntryList,
  type ActivityToolEntry,
} from "@/modules/agent-activity/AgentActivityTranscript";
import {
  summarizeActivityWork,
  humanizeToolName,
} from "@/modules/agent-activity/AgentActivityModel";
import {
  AgentGoalCard,
  AgentPlanCard,
} from "@/modules/agent-activity/AgentGoalPlanCards";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineRunNodeRead,
} from "../api";
import {
  pipelineOutputDownloadOptions,
  pipelineOutputDownloadUrl,
  RUN_TERMINAL_STATUSES,
} from "../api";
import { outputAssetLabel } from "../managedPipelineUi";
import { failedTally } from "../pipelineRunUi";
import {
  Inspector,
  InspectorBody,
  InspectorHeader,
  InspectorSectionLabel,
  InspectorSubtitle,
  InspectorTitle,
} from "./Inspector";
import { StepModalFooter } from "./StepModalFooter";
import { AgentTaskGoalEditor } from "./AgentTaskGoalEditor";
import { InspectorConfigEditor } from "./InspectorConfigEditor";
import { NodeContractPanel } from "./NodeContractPanel";
import { RunNodeActivityDetails } from "./RunNodeActivityDetails";
import { useRunEvents } from "../useRunEvents";
import { LoadEarlierRunEvents } from "../PipelineRunEventLog";
import { PurgeNodeOutputsButton } from "./PurgeNodeOutputsButton";
import { formatTime } from "../pipelineRunEventText";
import { RunNodeFailureDetails } from "./RunNodeFailureDetails";
import { hasSettingsFix } from "@/api/planRefusal";
import { NodeInputsSections } from "./NodeInputsSections";
import { StepOutputFolderSection } from "./StepOutputFolderSection";

import {
  latestActivityToolEntry,
  pipelineActivityEntries,
} from "./agentTaskActivity";
import { useI18n, defineText } from "@/lib/i18n";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  graphNode: ManagedPipelineGraphNode | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
  runNode: ManagedPipelineRunNodeRead | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onDeleteStep: () => void;
  deletingStep: boolean;
  onRunStep: () => void;
  onCancelRun?: () => void;
  cancellingRun: boolean;
  canCancelRun: boolean;
}

export function AgentTaskInspector({
  open,
  onOpenChange,
  definition,
  node,
  graphNode,
  graphNodesByKey,
  nodeTypeDefinition,
  runNode,
  onDefinitionUpdated,
  onDeleteStep,
  deletingStep,
  onRunStep,
  onCancelRun,
  cancellingRun,
  canCancelRun,
}: Props) {
  const { t: i18nT } = useI18n();
  const agentTaskId =
    typeof node.config.agent_task_id === "string"
      ? node.config.agent_task_id
      : null;

  return (
    <Inspector open={open} onOpenChange={onOpenChange}>
      <InspectorHeader>
        <AgentTaskLogo className="h-4 w-4" aria-hidden />
        <div className="min-w-0 flex-1">
          <InspectorTitle>
            {node.display_name || i18nT("Agent task")}
          </InspectorTitle>
          <InspectorSubtitle>
            {i18nT("An AI agent does this step")}
          </InspectorSubtitle>
        </div>
      </InspectorHeader>
      <InspectorBody>
        <NodeContractPanel
          node={node}
          definition={definition}
          graphNode={graphNode}
          graphNodesByKey={graphNodesByKey}
          nodeTypeDefinition={nodeTypeDefinition}
        />
        <NodeInputsSections
          definition={definition}
          node={node}
          nodeTypeDefinition={nodeTypeDefinition ?? null}
          onDefinitionUpdated={onDefinitionUpdated}
        />
        <StepOutputFolderSection
          definition={definition}
          node={node}
          onDefinitionUpdated={onDefinitionUpdated}
        />
        {agentTaskId ? <AgentTaskGoalEditor agentTaskId={agentTaskId} /> : null}
        <InspectorConfigEditor
          definition={definition}
          node={node}
          nodeTypeDefinition={nodeTypeDefinition}
          onDefinitionUpdated={onDefinitionUpdated}
          title={i18nT("Task settings")}
        />
        {runNode && (
          <div>
            <InspectorSectionLabel>
              {i18nT("Last run on this pipeline")}
            </InspectorSectionLabel>
            <AgentRunProgressCard
              runNode={runNode}
              projectId={definition.project_id}
            />
          </div>
        )}
      </InspectorBody>
      <StepModalFooter
        definition={definition}
        node={node}
        onDefinitionUpdated={onDefinitionUpdated}
        nodeTypeDefinition={nodeTypeDefinition}
        onDeleteStep={onDeleteStep}
        deletingStep={deletingStep}
        busy={canCancelRun}
        trailing={
          canCancelRun && onCancelRun ? (
            <Button
              variant="outline"
              onClick={onCancelRun}
              disabled={cancellingRun}
            >
              {cancellingRun ? (
                <IconLoader2 className="h-4 w-4 animate-spin" />
              ) : (
                <IconSquare className="h-4 w-4" />
              )}
              {cancellingRun ? i18nT("Cancelling...") : i18nT("Cancel run")}
            </Button>
          ) : null
        }
        run={{
          onRun: onRunStep,
          blockedReason: canCancelRun
            ? i18nT("This step is running. Cancel it or wait for it to finish.")
            : null,
        }}
        onClose={() => onOpenChange(false)}
      />
    </Inspector>
  );
}

function AgentRunProgressCard({
  runNode,
  projectId,
}: {
  runNode: ManagedPipelineRunNodeRead;
  projectId: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const terminal = RUN_TERMINAL_STATUSES.has(runNode.status);
  const failed = failedTally(runNode);
  const runEvents = useRunEvents(runNode.run_id, {
    terminal,
    limit: 500,
    intervalMs: 1500,
    nodeKey: runNode.node_key,
  });
  const events = useMemo(() => runEvents.events ?? [], [runEvents.events]);
  const error = runEvents.error;

  const activityEntries = useMemo(
    () => pipelineActivityEntries(events),
    [events],
  );
  const workSummary = useMemo(
    () =>
      summarizeActivityWork(
        activityEntries.filter(
          (entry): entry is ActivityToolEntry => entry.kind === "tool",
        ),
        humanizeToolName,
      ),
    [activityEntries],
  );
  const latestToolEntry = latestActivityToolEntry(activityEntries);
  const hasDeliverable = runNode.output_assets.some(
    (asset) => !INTERNAL_OUTPUT_KINDS.has(String(asset.asset_kind)),
  );
  const status = agentRunStatus(
    runNode.status,
    failed,
    latestToolEntry,
    hasDeliverable,
  );
  const searchCoverage = readSearchCoverage(runNode.counts);

  return (
    <div className="mt-2 rounded-lg border border-border bg-background shadow-sm">
      <div className="flex items-start gap-3 px-3 py-3">
        <span
          className={`mt-1 h-2 w-2 shrink-0 rounded-full ${status.dotClass}`}
        />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <span className="font-medium text-foreground">
              {i18nT(status.label)}
            </span>
            {runNode.status === "running" || runNode.status === "pending" ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
            ) : null}
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
            <span>{i18nT(status.detail)}</span>
            {runNode.started_at ? (
              <>
                <span className="text-muted-foreground/40">·</span>
                <span className="inline-flex items-center gap-1">
                  <IconClock className="h-3.5 w-3.5" aria-hidden />
                  {i18nRich("Started {value0}", {
                    value0: formatTime(runNode.started_at),
                  })}
                </span>
              </>
            ) : null}
            {failed > 0 ? (
              <>
                <span className="text-muted-foreground/40">·</span>
                <span className="inline-flex items-center gap-1 text-destructive">
                  <IconAlertTriangle className="h-3.5 w-3.5" aria-hidden />
                  {i18nT("{count, plural, one {# issue} other {# issues}}", {
                    count: failed,
                  })}
                </span>
              </>
            ) : null}
            {searchCoverage ? (
              <>
                <span className="text-muted-foreground/40">·</span>
                <span
                  className="tabular-nums"
                  title={i18nT(
                    "Retrieval coverage: assets surfaced by agent search vs read vs cited",
                  )}
                >
                  {i18nT(
                    "coverage frontier {value0} · read {value1} · cited {value2}",
                    {
                      value0: searchCoverage.frontier,
                      value1: searchCoverage.read,
                      value2: searchCoverage.cited,
                    },
                  )}
                </span>
              </>
            ) : null}
          </div>
        </div>
      </div>

      <div className="border-t border-border px-3 py-2">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-caption font-medium uppercase tracking-wide text-muted-foreground">
          <span>{i18nT("Activity")}</span>
          {workSummary.stepCount > 0 ? (
            <span className="normal-case tracking-normal tabular-nums">
              {i18nT("{count, plural, one {· # step} other {· # steps}}", {
                count: workSummary.stepCount,
              })}
            </span>
          ) : null}
          <ActivityWorkBadges
            errorCount={workSummary.errorCount}
            attentionCount={workSummary.attentionCount}
          />
        </div>
        {activityEntries.length > 0 ? (
          <div className="max-h-96 overflow-y-auto pr-1">
            <LoadEarlierRunEvents runEvents={runEvents} />
            <AgentActivityEntryList
              entries={activityEntries}
              humanizeToolName={humanizeToolName}
              renderRichResult={renderAgentTaskRichResult}
            />
          </div>
        ) : (
          <div className="rounded-md border border-border/60 bg-muted/10 px-3 py-2 text-xs text-muted-foreground">
            {i18nT("No detailed agent activity was recorded for this run.")}
          </div>
        )}
      </div>

      {runNode.output_assets.length > 0 ? (
        <AgentRunOutputs runNode={runNode} projectId={projectId} />
      ) : null}

      {runNode.status === "failed" ? (
        // Open when the fix is a setting, so the AI settings action shows.
        <details
          className="border-t border-border"
          open={hasSettingsFix(runNode.error_code)}
        >
          <summary className="cursor-pointer px-3 py-2 text-caption font-medium uppercase tracking-wide text-muted-foreground underline-offset-2 hover:underline">
            {i18nT("Failure details")}
          </summary>
          <div className="px-3 pb-3">
            <RunNodeFailureDetails runNode={runNode} />
          </div>
        </details>
      ) : null}

      {error ? (
        <div className="border-t border-border px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      ) : null}

      <details className="border-t border-border">
        <summary className="cursor-pointer px-3 py-2 text-caption font-medium uppercase tracking-wide text-muted-foreground underline-offset-2 hover:underline">
          {i18nT("Technical details")}
        </summary>
        <div className="px-3 pb-3">
          <RunNodeActivityDetails
            runNode={runNode}
            projectId={projectId}
            defaultOpen={false}
          />
          {runNode.output_assets.length > 0 && (
            <PurgeNodeOutputsButton
              definitionId={runNode.definition_id}
              nodeKey={runNode.node_key}
              className="mt-2 border-t border-border pt-2"
            />
          )}
        </div>
      </details>
    </div>
  );
}

function renderAgentTaskRichResult(entry: ActivityToolEntry): ReactNode {
  const result = entry.result;
  if (!result || entry.isError) return null;
  if (entry.tool === "update_plan") {
    return <AgentPlanCard input={entry.input} />;
  }
  if (entry.tool === "create_goal" || entry.tool === "update_goal") {
    return <AgentGoalCard tool={entry.tool} input={entry.input} />;
  }
  return null;
}

// The runtime always records the agent's conversation transcript and a run
// manifest as bookkeeping assets. Operators care about the actual deliverable
// (document/file/table), so those internal kinds are hidden from "Outputs".
const INTERNAL_OUTPUT_KINDS = new Set([
  "conversation",
  "workflow_agent_task_run",
]);

function AgentRunOutputs({
  runNode,
  projectId,
}: {
  runNode: ManagedPipelineRunNodeRead;
  projectId: string;
}) {
  const { t: i18nT } = useI18n();
  const deliverables = runNode.output_assets
    .map((output, index) => ({ output, index }))
    .filter(
      ({ output }) => !INTERNAL_OUTPUT_KINDS.has(String(output.asset_kind)),
    );

  if (deliverables.length === 0) {
    return (
      <div className="border-t border-border px-3 py-2">
        <div className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {i18nT("Deliverable")}
        </div>
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT(
            "This run didn&apos;t produce a document or file. If this step should deliver one, make sure the instructions ask the agent to create it.",
          )}
        </p>
      </div>
    );
  }

  return (
    <div className="border-t border-border px-3 py-2">
      <div className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {deliverables.length === 1
          ? i18nT("Deliverable")
          : i18nT("Deliverables")}
      </div>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {deliverables.map(({ output, index }) => {
          const options = pipelineOutputDownloadOptions(output);
          // Live runs carry the real asset id; link the label to the asset
          // page. Test-run outputs are ephemeral (asset_id is null) and only
          // offer the download links.
          const assetId =
            typeof output.asset_id === "string" ? output.asset_id : null;
          const assetPath = assetId
            ? assetOpenPath(String(output.asset_kind), projectId, assetId)
            : null;
          return (
            <div
              key={`${String(output.asset_kind)}-${String(output.asset_id)}-${index}`}
              className="inline-flex max-w-full items-center gap-1.5 rounded border border-border bg-muted/20 px-2 py-1 text-xs"
            >
              {assetPath ? (
                <Link
                  to={assetPath}
                  className="max-w-52 truncate font-medium text-primary underline-offset-2 hover:underline"
                >
                  {outputAssetLabel(output)}
                </Link>
              ) : (
                <span className="max-w-52 truncate font-medium text-foreground">
                  {outputAssetLabel(output)}
                </span>
              )}
              {options.map((option) => (
                <a
                  key={option.format}
                  href={pipelineOutputDownloadUrl(
                    runNode.run_id,
                    runNode.node_key,
                    index,
                    option.format,
                  )}
                  className="rounded bg-background px-1.5 py-0.5 text-caption font-medium text-primary underline-offset-2 hover:underline"
                >
                  {i18nT(option.label)}
                </a>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function agentRunStatus(
  status: string,
  failed: number,
  latestToolEntry?: ActivityToolEntry,
  hasDeliverable = true,
) {
  if (status === "running") {
    return {
      label: latestToolEntry
        ? humanizeToolName(latestToolEntry.tool)
        : defineText("Running step"),
      detail: latestToolEntry?.tool
        ? defineText("Using {value0}", {
            value0: humanizeToolName(latestToolEntry.tool),
          })
        : defineText("Test run"),
      dotClass: "bg-primary animate-pulse",
    };
  }
  if (status === "pending") {
    return {
      label: defineText("Waiting to start"),
      detail: defineText("The step is queued behind upstream work."),
      dotClass: "bg-muted-foreground",
    };
  }
  if (status === "succeeded") {
    return hasDeliverable
      ? {
          label: defineText("Step finished"),
          detail: defineText("Outputs are ready to inspect or download."),
          dotClass: "bg-emerald-500",
        }
      : {
          label: defineText("Finished without a deliverable"),
          detail: defineText(
            "The agent completed without creating a document or file. Check the step's instructions describe the deliverable.",
          ),
          dotClass: "bg-amber-500",
        };
  }
  if (status === "failed" || failed > 0) {
    return {
      label: defineText("Needs attention"),
      detail: defineText("The agent hit an issue before completing this step."),
      dotClass: "bg-destructive",
    };
  }
  if (status === "cancelled") {
    return {
      label: defineText("Run cancelled"),
      detail: defineText("The operator stopped this run."),
      dotClass: "bg-muted-foreground",
    };
  }
  return {
    label: status.replace(/_/g, " "),
    detail: defineText("Run status updated."),
    dotClass: "bg-muted-foreground",
  };
}

interface SearchCoverage {
  searches: number;
  frontier: number;
  read: number;
  cited: number;
}

function readSearchCoverage(
  counts: Record<string, unknown> | null | undefined,
): SearchCoverage | null {
  const value = counts?.search_coverage;
  if (typeof value !== "object" || value === null) return null;
  const record = value as Record<string, unknown>;
  const fields = ["searches", "frontier", "read", "cited"] as const;
  if (fields.some((field) => typeof record[field] !== "number")) return null;
  return {
    searches: record.searches as number,
    frontier: record.frontier as number,
    read: record.read as number,
    cited: record.cited as number,
  };
}
