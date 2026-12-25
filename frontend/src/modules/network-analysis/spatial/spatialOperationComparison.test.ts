import { describe, expect, it } from "vitest";

import type { OperationRunSummary } from "@/modules/approvals/api";

import {
  comparableSpatialRuns,
  parseSpatialOperationComparison,
  sameComparisonWorld,
  spatialRunControllerLabel,
  toggleSpatialComparisonRun,
} from "./spatialOperationComparison";

const HASH = "a".repeat(64);

function run(id: string, snapshotId: string): OperationRunSummary {
  return {
    id,
    project_id: "project-1",
    operation_type_id: "operation-1",
    target_entity_id: "entity-1",
    status: "succeeded",
    parameters: {},
    result: {
      resource_task: {
        external_task: {
          world_snapshot_id: snapshotId,
          spatial_outcome: outcome(id),
        },
      },
    },
    error: null,
    proposed_by: null,
    proposed_by_kind: "system",
    project_branch_id: null,
    created_at: "2026-08-25T08:00:00Z",
    operation_name: "move",
    operation_display_name: "Move",
    target_entity_name: "Robot",
    proposed_by_display_name: null,
  };
}

function outcome(entityId: string) {
  return {
    schema: "lodge.spatial-outcome.v1",
    frame_entity_id: "room-1",
    duration_seconds: 1,
    trajectories: [
      {
        entity_id: entityId,
        samples: [
          { offset_seconds: 0, position_m: [0, 0, 0] },
          { offset_seconds: 1, position_m: [1, 0, 0] },
        ],
      },
    ],
  };
}

function alternative(id: string) {
  return {
    operation_run_id: id,
    operation_name: "move",
    operation_display_name: "Move",
    status: "succeeded",
    task_type: "navigate",
    task_id: `task-${id}`,
    metric_evaluation_status: "passed",
    metrics: [
      {
        name: "duration_seconds",
        display_name: "Duration",
        unit: "s",
        value: 1,
        maximum: 2,
        passed: true,
      },
    ],
    spatial_outcome: outcome("robot-1"),
    controller: { name: "controller", version: "1" },
    policy: null,
    inference_count: null,
    evidence_manifest_sha256: null,
  };
}

function controlAudit(
  status: "identical" | "different" | "incomplete" = "identical",
) {
  return {
    schema: "lodge.external-task-comparison-control-audit.v1",
    status,
    controlled: status === "identical",
    missing_operation_run_ids: status === "incomplete" ? ["run-2"] : [],
    different_dimensions:
      status === "different" ? ["physics_contract_sha256"] : [],
  };
}

describe("spatial operation comparisons", () => {
  it("parses complete governed alternatives against one world", () => {
    const result = parseSpatialOperationComparison({
      schema: "lodge.external-task-outcome-comparison.v1",
      world_snapshot: { id: "snapshot-1", sha256: HASH },
      site_model_id: "site-1",
      target_entity_id: "entity-1",
      same_task_type: true,
      control_audit: controlAudit(),
      shared_metrics: [
        { name: "duration_seconds", display_name: "Duration", unit: "s" },
      ],
      alternatives: [alternative("run-1"), alternative("run-2")],
    });

    expect(result?.alternatives).toHaveLength(2);
    expect(result?.control_audit.controlled).toBe(true);
    expect(result?.shared_metrics[0]?.display_name).toBe("Duration");
    expect(result?.alternatives[0]?.spatial_outcome.trajectories).toHaveLength(
      1,
    );
  });

  it("rejects duplicate alternatives and incomplete outcomes", () => {
    const duplicate = {
      schema: "lodge.external-task-outcome-comparison.v1",
      world_snapshot: { id: "snapshot-1", sha256: HASH },
      site_model_id: "site-1",
      target_entity_id: "entity-1",
      same_task_type: true,
      control_audit: controlAudit(),
      shared_metrics: [],
      alternatives: [alternative("run-1"), alternative("run-1")],
    };
    expect(parseSpatialOperationComparison(duplicate)).toBeNull();
    expect(
      parseSpatialOperationComparison({
        ...duplicate,
        alternatives: [
          alternative("run-1"),
          { ...alternative("run-2"), spatial_outcome: null },
        ],
      }),
    ).toBeNull();
  });

  it("rejects inconsistent controlled-experiment provenance", () => {
    const base = {
      schema: "lodge.external-task-outcome-comparison.v1",
      world_snapshot: { id: "snapshot-1", sha256: HASH },
      site_model_id: "site-1",
      target_entity_id: "entity-1",
      same_task_type: true,
      shared_metrics: [],
      alternatives: [alternative("run-1"), alternative("run-2")],
    };

    expect(
      parseSpatialOperationComparison({
        ...base,
        control_audit: { ...controlAudit(), controlled: false },
      }),
    ).toBeNull();
    expect(
      parseSpatialOperationComparison({
        ...base,
        control_audit: controlAudit("different"),
      })?.control_audit.different_dimensions,
    ).toEqual(["physics_contract_sha256"]);
  });

  it("offers only runs with another replayable outcome from the same snapshot", () => {
    const first = run("run-1", "snapshot-a");
    const second = run("run-2", "snapshot-a");
    const isolated = run("run-3", "snapshot-b");

    expect(
      comparableSpatialRuns([first, isolated, second]).map((row) => row.id),
    ).toEqual(["run-1", "run-2"]);
    expect(sameComparisonWorld(first, second)).toBe(true);
    expect(sameComparisonWorld(first, isolated)).toBe(false);
  });

  it("identifies a run by its recorded policy before comparison", () => {
    const candidate = run("run-1", "snapshot-a");
    const resourceTask = candidate.result!.resource_task as Record<
      string,
      unknown
    >;
    const externalTask = resourceTask.external_task as Record<string, unknown>;
    externalTask.result = {
      policy: { name: "NavigationPolicy", version: "2" },
    };

    expect(spatialRunControllerLabel(candidate)).toBe("NavigationPolicy v2");
  });

  it("adds and removes alternatives without mutating the previous selection", () => {
    const first = run("run-1", "snapshot-a");
    const second = run("run-2", "snapshot-a");
    const comparable = [first, second];
    const empty = new Set<string>();
    const one = toggleSpatialComparisonRun(empty, first, comparable);
    const two = toggleSpatialComparisonRun(one, second, comparable);
    const removed = toggleSpatialComparisonRun(two, first, comparable);

    expect(empty.size).toBe(0);
    expect([...two]).toEqual(["run-1", "run-2"]);
    expect([...removed]).toEqual(["run-2"]);
  });

  it("starts a new selection when the immutable world changes", () => {
    const first = run("run-1", "snapshot-a");
    const otherWorld = run("run-2", "snapshot-b");
    const selected = toggleSpatialComparisonRun(
      new Set([first.id]),
      otherWorld,
      [first, otherWorld],
    );

    expect([...selected]).toEqual(["run-2"]);
  });

  it("caps one comparison at four alternatives", () => {
    const candidates = Array.from({ length: 5 }, (_, index) =>
      run(`run-${index + 1}`, "snapshot-a"),
    );
    const selected = toggleSpatialComparisonRun(
      new Set(candidates.slice(0, 4).map((candidate) => candidate.id)),
      candidates[4]!,
      candidates,
    );

    expect([...selected]).toEqual(["run-1", "run-2", "run-3", "run-4"]);
  });
});
