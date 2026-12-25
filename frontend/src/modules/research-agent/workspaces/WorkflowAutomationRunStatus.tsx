import { IconLoader2 } from "@tabler/icons-react";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunRead,
} from "@/modules/pipelines/api";

import {
  activeRunNode,
  runNodeDisplayName,
  runNodePhaseLabel,
} from "./WorkflowAutomationWorkspaceModel";
import { useI18n } from "@/lib/i18n";
import { withheldRunText } from "@/modules/pipelines/runWithheldText";

export function WorkflowAutomationRunStatus({
  definition,
  run,
}: {
  definition: ManagedPipelineDefinition;
  run: ManagedPipelineRunRead;
}) {
  const { t: i18nT } = useI18n();
  const queued = run.status === "pending";
  const node = queued ? null : activeRunNode(run);
  const nodeName = runNodeDisplayName(definition, node);
  const phase = runNodePhaseLabel(node);
  const onBranch = Boolean(run.project_branch_id);

  return (
    <div
      className="flex min-h-9 items-center gap-2 border-b border-sky-300/50 bg-sky-500/10 px-3 py-1.5 text-xs text-foreground"
      role="status"
      aria-live="polite"
      data-testid="automation-active-run-status"
    >
      <IconLoader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-sky-600" />
      <span className="shrink-0 font-semibold">
        {queued
          ? onBranch
            ? i18nT("Branch run queued")
            : i18nT("Main run queued")
          : onBranch
            ? i18nT("Branch run in progress")
            : i18nT("Main run in progress")}
      </span>
      {nodeName ? (
        <>
          <span className="text-muted-foreground" aria-hidden>
            ·
          </span>
          <span className="min-w-0 truncate">
            <span className="font-medium">{nodeName}</span>
            {phase ? (
              <span className="text-muted-foreground"> — {phase}</span>
            ) : null}
          </span>
        </>
      ) : (
        <span className="text-muted-foreground">
          {queued ? i18nT("Waiting for a worker") : i18nT("Preparing workflow")}
        </span>
      )}
      {run.content_withheld && (
        <span className="min-w-0 truncate">
          {withheldRunText(run.content_withheld_reason)}
        </span>
      )}
    </div>
  );
}
