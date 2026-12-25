import type { ReadTransport } from "./transport.js";

export interface PipelineTrigger {
  definition_id: string;
  trigger_key: string;
  name: string;
  input_schema: Record<string, unknown>;
}

/** Live progress of a running step that runs a model, read from the model run. */
export interface PipelineRunNodeProgress {
  /** Where the model run is in its lifecycle, for example `awaiting_runner`. */
  phase: string | null;
  /** The runner's own stage name while it works, for example `vision`. */
  stage: string | null;
  percent: number | null;
  message: string | null;
  updated_at: string;
}

export interface PipelineRunNode {
  name: string;
  status: string;
  started_at: string | null;
  progress: PipelineRunNodeProgress | null;
}

export interface PipelineRun {
  id: string;
  definition_id: string;
  status: string;
  error: string | null;
  cancel_requested: boolean;
  nodes: PipelineRunNode[];
  /** The trigger inputs the caller submitted. */
  inputs: Record<string, unknown> | null;
  created_at: string;
}

// prettier-ignore
export const PIPELINE_ENDPOINTS = {
  "list": {"method": "GET", "path": "/projects/{project_id}/pipeline-triggers"},
  "start": {"method": "POST", "path": "/projects/{project_id}/pipeline-triggers/{definition_id}/{trigger_key}/runs"},
  "runs": {"method": "GET", "path": "/projects/{project_id}/pipeline-runs"},
  "status": {"method": "GET", "path": "/projects/{project_id}/pipeline-runs/{run_id}"},
  "cancel": {"method": "POST", "path": "/projects/{project_id}/pipeline-runs/{run_id}/cancel"}
} as const;

export function pipelineRoutePattern(
  name: keyof typeof PIPELINE_ENDPOINTS,
  project: string,
  uuid: string,
): RegExp {
  const patterns: Record<string, string> = {
    project_id: project,
    definition_id: uuid,
    run_id: uuid,
    trigger_key: "[^/]{1,1536}",
  };
  return new RegExp(
    "^" +
      PIPELINE_ENDPOINTS[name].path.replace(/\{(\w+)\}/g, (_, key: string) => {
        const value = patterns[key];
        if (value === undefined)
          throw new Error("Unknown pipeline route parameter.");
        return value;
      }) +
      "$",
    "i",
  );
}
const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
function identifier(id: string): string {
  if (!UUID.test(id))
    throw new TypeError("Pipeline identifier must be a UUID.");
  return id;
}

/** Execute only triggers explicitly approved by the project's pipeline author. */
function onlyOptions(method: string, options: object, allowed: string[]): void {
  for (const key of Object.keys(options))
    if (!allowed.includes(key))
      throw new TypeError(`Unknown ${method} option: ${key}`);
}

export function createPipelineRuns(
  transport: ReadTransport,
  projectId: string,
) {
  const path = (
    name: keyof typeof PIPELINE_ENDPOINTS,
    values: Record<string, string> = {},
  ) =>
    PIPELINE_ENDPOINTS[name].path.replace(/\{(\w+)\}/g, (_, key: string) => {
      const value =
        key === "project_id" ? encodeURIComponent(projectId) : values[key];
      if (value === undefined)
        throw new Error("Missing pipeline route parameter.");
      return value;
    });
  return {
    listPipelineTriggers: () =>
      transport.get(path("list"), {}) as Promise<PipelineTrigger[]>,
    startPipelineRun(
      definitionId: string,
      triggerKey: string,
      payload: Record<string, unknown>,
      options: { eventId?: string } = {},
    ): Promise<PipelineRun> {
      if (!triggerKey || triggerKey.length > 128)
        throw new TypeError("Select a pipeline trigger.");
      onlyOptions("startPipelineRun", options, ["eventId"]);
      return transport.post(
        path("start", {
          definition_id: identifier(definitionId),
          trigger_key: encodeURIComponent(triggerKey),
        }),
        {},
        { payload, ...(options.eventId ? { event_id: options.eventId } : {}) },
      ) as Promise<PipelineRun>;
    },
    /** The caller's own app-trigger runs, newest first; `active` keeps only unfinished ones. */
    listPipelineRuns(
      options: { active?: boolean; limit?: number } = {},
    ): Promise<PipelineRun[]> {
      onlyOptions("listPipelineRuns", options, ["active", "limit"]);
      if (
        options.limit !== undefined &&
        (!Number.isSafeInteger(options.limit) ||
          options.limit < 1 ||
          options.limit > 50)
      )
        throw new TypeError("limit must be an integer from 1 to 50.");
      return transport.get(path("runs"), {
        ...(options.active ? { active: true } : {}),
        ...(options.limit !== undefined ? { limit: options.limit } : {}),
      }) as Promise<PipelineRun[]>;
    },
    getPipelineRun: (runId: string) =>
      transport.get(
        path("status", { run_id: identifier(runId) }),
        {},
      ) as Promise<PipelineRun>,
    cancelPipelineRun: (runId: string) =>
      transport.post(
        path("cancel", { run_id: identifier(runId) }),
        {},
        {},
      ) as Promise<{ status: string }>,
  };
}

export type PipelineRuns = ReturnType<typeof createPipelineRuns>;
