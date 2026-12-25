import { describe, expect, it } from "vitest";

import {
  activeRunNode,
  hasLiveRunInFlight,
  newestActiveRun,
  runNodeDisplayName,
  runNodePhaseLabel,
  workflowIdFrom,
} from "./WorkflowAutomationWorkspaceModel";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunRead,
} from "@/modules/pipelines/api";

describe("workflowIdFrom", () => {
  it("prefers workspace_id, then falls back through the id aliases", () => {
    expect(workflowIdFrom({ workspace_id: "a" })).toBe("a");
    expect(workflowIdFrom({ workspaceId: "b" })).toBe("b");
    expect(workflowIdFrom({ workflow_id: "c" })).toBe("c");
    expect(workflowIdFrom({ definition_id: "d" })).toBe("d");
  });

  it("returns null for missing or empty ids", () => {
    expect(workflowIdFrom(null)).toBeNull();
    expect(workflowIdFrom({})).toBeNull();
    expect(workflowIdFrom({ workspace_id: "" })).toBeNull();
  });
});

function run(
  id: string,
  status: string,
  nodeStatus = status,
): ManagedPipelineRunRead {
  return {
    id,
    definition_id: "definition",
    project_id: "project",
    project_branch_id: null,
    trigger_id: null,
    run_key: id,
    definition_version: 1,
    trigger_reason: "manual",
    status,
    actor_id: null,
    service_identity: null,
    input_fingerprints: { test_run: true },
    output_assets: [],
    aggregate_counts: {},
    terminal_error_summary: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-07-29T00:00:00Z",
    updated_at: "2026-07-29T00:00:00Z",
    nodes: [
      {
        id: `${id}-node`,
        run_id: id,
        definition_id: "definition",
        project_id: "project",
        node_id: null,
        node_key: "enrich",
        node_type: "agent_task",
        status: nodeStatus,
        attempt_count: 1,
        input_fingerprints: {},
        output_assets: [],
        counts: { phase_label: "Researching public sources" },
        error_samples: [],
        skipped_reason: null,
        started_at: null,
        completed_at: null,
        created_at: "2026-07-29T00:00:00Z",
        updated_at: "2026-07-29T00:00:00Z",
      },
    ],
  };
}

describe("active pipeline run presentation", () => {
  it("keeps an older active run visible when the newest row is terminal", () => {
    expect(
      newestActiveRun([run("done", "succeeded"), run("active", "running")])?.id,
    ).toBe("active");
  });

  it("keeps editing locked when a Main run overlaps a newer branch run", () => {
    const branch = run("branch", "running");
    const main = run("main", "running");
    main.input_fingerprints = {};

    expect(newestActiveRun([branch, main])?.id).toBe("branch");
    expect(hasLiveRunInFlight([branch, main])).toBe(true);
  });

  it("reports the running node and its persisted phase", () => {
    const active = run("active", "running");
    const node = activeRunNode(active);
    expect(node?.node_key).toBe("enrich");
    expect(runNodePhaseLabel(node)).toBe("Researching public sources");
    expect(
      runNodeDisplayName(
        {
          nodes: [
            { node_key: "enrich", display_name: "Public web enrichment" },
          ],
        } as ManagedPipelineDefinition,
        node,
      ),
    ).toBe("Public web enrichment");
  });
});
