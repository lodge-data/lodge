import type { ManagedPipelineRunNodeRead, ManagedPipelineRunRead } from "./api";

export function testRun(
  overrides: Partial<ManagedPipelineRunRead> = {},
): ManagedPipelineRunRead {
  return {
    id: "run-00000001",
    definition_id: "pipeline",
    project_id: "project",
    project_branch_id: null,
    trigger_id: null,
    run_key: "run",
    definition_version: 3,
    trigger_reason: "manual",
    status: "succeeded",
    actor_id: null,
    service_identity: null,
    input_fingerprints: {},
    output_assets: [],
    aggregate_counts: {},
    terminal_error_summary: null,
    started_at: "2026-10-30T14:00:00Z",
    completed_at: "2026-10-30T14:01:40Z",
    created_at: "2026-10-30T14:00:00Z",
    updated_at: "2026-10-30T14:01:40Z",
    nodes: [],
    content_withheld: false,
    ...overrides,
  };
}

export function testStep(
  overrides: Partial<ManagedPipelineRunNodeRead> = {},
): ManagedPipelineRunNodeRead {
  return {
    id: `node-${overrides.node_key ?? "ingest"}`,
    run_id: "run-00000001",
    definition_id: "pipeline",
    project_id: "project",
    node_id: null,
    node_key: "ingest",
    node_type: "transform_run",
    status: "succeeded",
    attempt_count: 1,
    input_fingerprints: {},
    output_assets: [],
    counts: {},
    error_samples: [],
    skipped_reason: null,
    started_at: "2026-10-30T14:00:00Z",
    completed_at: "2026-10-30T14:00:50Z",
    created_at: "2026-10-30T14:00:00Z",
    updated_at: "2026-10-30T14:00:50Z",
    ...overrides,
  };
}
