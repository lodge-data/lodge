import { useEffect, useState } from "react";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunRead,
} from "@/modules/pipelines/api";
import { getManagedPipelineRun } from "@/modules/pipelines/api";
import { PipelineHistoryPane } from "@/modules/pipelines/PipelineHistoryPane";
import { PipelineRunDetail } from "@/modules/pipelines/PipelineRunDetail";
import { useProjectOwnerNames } from "@/modules/workspace/useProjectOwnerNames";
import { useI18n } from "@/lib/i18n";

/**
 * The History tab: the run list, and a page per run. Starting a run from a
 * run's page opens the new run's page.
 */
export function WorkflowRunHistoryView({
  definition,
  runs,
  branchName,
  initialRunId,
  starting,
  onShowOnCanvas,
  onRerun,
  onRerunFrom,
}: {
  definition: ManagedPipelineDefinition;
  runs: ManagedPipelineRunRead[];
  branchName: string | null;
  /** The run the canvas is showing, reopened when the operator comes back. */
  initialRunId: string | null;
  starting: boolean;
  onShowOnCanvas: (runId: string) => void;
  onRerun: () => Promise<ManagedPipelineRunRead | null>;
  onRerunFrom: (nodeKey: string) => Promise<ManagedPipelineRunRead | null>;
}) {
  const { t: i18nT } = useI18n();
  const [openRunId, setOpenRunId] = useState<string | null>(initialRunId);
  const [linkedRun, setLinkedRun] = useState<ManagedPipelineRunRead | null>(
    null,
  );
  const [linkedError, setLinkedError] = useState<string | null>(null);
  useEffect(() => setOpenRunId(initialRunId), [initialRunId]);
  useEffect(() => {
    if (!openRunId || runs.some((run) => run.id === openRunId)) return;
    const abort = new AbortController();
    setLinkedError(null);
    setLinkedRun(null);
    void getManagedPipelineRun(openRunId, abort.signal)
      .then((run) => {
        if (!abort.signal.aborted && run.definition_id === definition.id)
          setLinkedRun(run);
        else if (!abort.signal.aborted) setLinkedError(i18nT("Run not found"));
      })
      .catch((error: unknown) => {
        if (!abort.signal.aborted)
          setLinkedError(
            error instanceof Error ? error.message : i18nT("Run not found"),
          );
      });
    return () => abort.abort();
  }, [definition.id, i18nT, openRunId, runs]);
  const personName = useProjectOwnerNames(definition.project_id);
  const openRun = openRunId
    ? (runs.find((run) => run.id === openRunId) ??
      (linkedRun?.id === openRunId ? linkedRun : null))
    : null;

  const openStarted = async (start: Promise<ManagedPipelineRunRead | null>) => {
    const started = await start;
    if (started) setOpenRunId(started.id);
  };

  if (!openRun) {
    return (
      <>
        {linkedError && <p role="alert">{linkedError}</p>}
        <PipelineHistoryPane
          runs={runs}
          definition={definition}
          personName={personName}
          onPick={setOpenRunId}
        />
      </>
    );
  }
  return (
    <PipelineRunDetail
      run={openRun}
      runs={runs}
      definition={definition}
      personName={personName}
      branchName={branchName ?? i18nT("Main")}
      starting={starting}
      onBack={() => setOpenRunId(null)}
      onShowOnCanvas={() => onShowOnCanvas(openRun.id)}
      onRerun={() => void openStarted(onRerun())}
      onRerunFrom={(nodeKey) => void openStarted(onRerunFrom(nodeKey))}
    />
  );
}
