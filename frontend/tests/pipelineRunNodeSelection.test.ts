import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineRunNodeRead,
  ManagedPipelineRunRead,
} from "@/modules/pipelines/managedPipelineRunsApi";
import { displayRunNodesByKey } from "@/modules/pipelines/pipelineRunNodeSelection";

function runNode(
  nodeKey: string,
  overrides: Partial<ManagedPipelineRunNodeRead>,
): ManagedPipelineRunNodeRead {
  return {
    id: `${nodeKey}-node`,
    run_id: "run",
    definition_id: "definition",
    project_id: "project",
    node_id: null,
    node_key: nodeKey,
    node_type: "agent_run",
    status: "pending",
    attempt_count: 0,
    input_fingerprints: {},
    output_assets: [],
    counts: {},
    error_samples: [],
    skipped_reason: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-07-09T00:00:00Z",
    updated_at: "2026-07-09T00:00:00Z",
    ...overrides,
  };
}

function run(
  id: string,
  nodes: ManagedPipelineRunNodeRead[],
): ManagedPipelineRunRead {
  return {
    id,
    definition_id: "definition",
    project_id: "project",
    trigger_id: null,
    run_key: id,
    definition_version: 1,
    trigger_reason: "manual",
    status: "succeeded",
    actor_id: null,
    service_identity: null,
    input_fingerprints: {},
    output_assets: [],
    aggregate_counts: {},
    terminal_error_summary: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-07-09T00:00:00Z",
    updated_at: "2026-07-09T00:00:00Z",
    nodes,
  };
}

describe("displayRunNodesByKey", () => {
  it("ignores outside-scope placeholders from newer partial runs", () => {
    const priorUpstream = runNode("upstream", {
      run_id: "prior",
      status: "succeeded",
      output_assets: [
        {
          asset_kind: "primitive_asset_bundle",
          role: "ontology_entities",
          row_count: 3,
        },
      ],
    });
    const latestPlaceholder = runNode("upstream", {
      run_id: "latest",
      status: "skipped",
      skipped_reason: "outside partial run scope",
      output_assets: [],
    });
    const latestTarget = runNode("target", {
      run_id: "latest",
      status: "running",
    });

    const selected = displayRunNodesByKey([
      run("latest", [latestPlaceholder, latestTarget]),
      run("prior", [priorUpstream]),
    ]);

    expect(selected.get("upstream")).toBe(priorUpstream);
    expect(selected.get("target")).toBe(latestTarget);
  });

  it("does not display a placeholder when no real node result exists", () => {
    const latestPlaceholder = runNode("upstream", {
      status: "skipped",
      skipped_reason: "outside partial run scope",
    });

    const selected = displayRunNodesByKey([run("latest", [latestPlaceholder])]);

    expect(selected.has("upstream")).toBe(false);
  });
});
