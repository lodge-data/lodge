import { useCallback, useMemo } from "react";

import { usePolledFetch } from "@/hooks/usePolledFetch";

import type { ModelVersion } from "./api";
import {
  fetchModelPipelineSteps,
  type ModelPipelineStep,
} from "./videoModelApi";

/** One pipeline that predicts with the model, and the versions its Predict steps run. */
export interface PipelineRow {
  definitionId: string;
  name: string;
  versions: number[];
}

/** One row per pipeline (a pipeline may hold several Predict steps for the model). */
export function pipelinesRunningModel(
  steps: ModelPipelineStep[],
): PipelineRow[] {
  const byDefinition = new Map<string, PipelineRow>();
  for (const step of steps) {
    const row = byDefinition.get(step.definition_id) ?? {
      definitionId: step.definition_id,
      name: step.definition_name,
      versions: [],
    };
    if (!row.versions.includes(step.version)) row.versions.push(step.version);
    byDefinition.set(step.definition_id, row);
  }
  return [...byDefinition.values()].sort((a, b) =>
    a.name.localeCompare(b.name),
  );
}

/** Whether every Predict step in the pipeline already runs ``version``. */
export function runsOnly(row: PipelineRow, version: ModelVersion): boolean {
  return row.versions.length === 1 && row.versions[0] === version.version;
}

/** Pipelines not already running ``version``: the default selection. */
export function pipelinesToSwitch(
  rows: PipelineRow[],
  version: ModelVersion,
): string[] {
  return rows
    .filter((row) => !runsOnly(row, version))
    .map((row) => row.definitionId);
}

/** The pipelines that predict with this model, loaded while ``open``. */
export function usePipelinesRunningModel(modelId: string, open: boolean) {
  const load = useCallback(
    async () => pipelinesRunningModel(await fetchModelPipelineSteps(modelId)),
    [modelId],
  );
  const { data, error } = usePolledFetch(
    open ? `pipelines:${modelId}` : null,
    load,
    null,
  );
  // A stable empty list, so effects keyed on the rows do not run on every render.
  const rows = useMemo(() => data ?? [], [data]);
  return {
    rows,
    loading: open && data === null && error === null,
    failed: error,
  };
}
