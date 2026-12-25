import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SpatialOperationComparisonPanel } from "./SpatialOperationComparisonPanel";
import type { SpatialOperationComparison } from "./spatialOperationComparison";

const outcome = {
  schema: "lodge.spatial-outcome.v1" as const,
  frame_entity_id: "room-1",
  duration_seconds: 1,
  trajectories: [
    {
      entity_id: "robot-1",
      samples: [
        {
          offset_seconds: 0,
          position_m: [0, 0, 0] as [number, number, number],
        },
        {
          offset_seconds: 1,
          position_m: [1, 0, 0] as [number, number, number],
        },
      ],
    },
  ],
};

const comparison: SpatialOperationComparison = {
  schema: "lodge.external-task-outcome-comparison.v1",
  world_snapshot: { id: "snapshot-1", sha256: "a".repeat(64) },
  site_model_id: "site-1",
  target_entity_id: "robot-1",
  same_task_type: true,
  control_audit: {
    schema: "lodge.external-task-comparison-control-audit.v1",
    status: "identical",
    controlled: true,
    missing_operation_run_ids: [],
    different_dimensions: [],
  },
  shared_metrics: [
    { name: "duration_seconds", display_name: "Duration", unit: "s" },
  ],
  alternatives: [
    {
      operation_run_id: "run-programmed",
      operation_name: "open_drawer",
      operation_display_name: "Programmed motion",
      status: "succeeded",
      task_type: "manipulation",
      task_id: "task-1",
      metric_evaluation_status: "passed",
      metrics: [
        {
          name: "duration_seconds",
          display_name: "Duration",
          unit: "s",
          value: 3.4,
          passed: true,
        },
      ],
      spatial_outcome: outcome,
      controller: { name: "FrankaDeterministicDrawerIK", version: "1" },
      policy: null,
      inference_count: null,
      evidence_manifest_sha256: null,
    },
    {
      operation_run_id: "run-learned",
      operation_name: "open_drawer",
      operation_display_name: "Learned motion",
      status: "succeeded",
      task_type: "manipulation",
      task_id: "task-2",
      metric_evaluation_status: "passed",
      metrics: [
        {
          name: "duration_seconds",
          display_name: "Duration",
          unit: "s",
          value: 0.77,
          passed: true,
        },
      ],
      spatial_outcome: outcome,
      controller: { name: "FrankaOpenDrawerPolicy", version: null },
      policy: {
        name: "drawer-policy",
        version: "1",
        checkpoint_sha256: "b".repeat(64),
        configuration_sha256: "c".repeat(64),
      },
      inference_count: 309,
      evidence_manifest_sha256: "d".repeat(64),
    },
    {
      operation_run_id: "run-unattributed",
      operation_name: "open_drawer",
      operation_display_name: "Imported outcome",
      status: "succeeded",
      task_type: "manipulation",
      task_id: "task-3",
      metric_evaluation_status: null,
      metrics: [],
      spatial_outcome: outcome,
      controller: null,
      policy: null,
      inference_count: null,
      evidence_manifest_sha256: null,
    },
  ],
};

describe("SpatialOperationComparisonPanel", () => {
  it("shows a compact governed metric matrix and active outcome", () => {
    const markup = renderToStaticMarkup(
      <SpatialOperationComparisonPanel
        comparison={comparison}
        activeRunId="run-learned"
        onSelect={() => undefined}
        onClose={() => undefined}
      />,
    );

    expect(markup).toContain("Same verified world");
    expect(markup).toContain("Controlled inputs match");
    expect(markup).toContain("Programmed motion");
    expect(markup).toContain("Learned motion");
    expect(markup).toContain("drawer-policy v1 · learned policy");
    expect(markup).toContain("Controller provenance unavailable");
    expect(markup).toContain("Completed");
    expect(markup).toContain('aria-pressed="true"');
    expect(markup).toContain("Close alternate future comparison");
  });

  it("warns when the compared outcomes do not share controlled inputs", () => {
    const markup = renderToStaticMarkup(
      <SpatialOperationComparisonPanel
        comparison={{
          ...comparison,
          control_audit: {
            ...comparison.control_audit,
            status: "different",
            controlled: false,
            different_dimensions: ["physics_contract_sha256"],
          },
        }}
        activeRunId="run-learned"
        onSelect={() => undefined}
        onClose={() => undefined}
      />,
    );

    expect(markup).toContain("Experimental inputs differ");
  });

  it("warns when an outcome lacks controlled-experiment evidence", () => {
    const markup = renderToStaticMarkup(
      <SpatialOperationComparisonPanel
        comparison={{
          ...comparison,
          control_audit: {
            ...comparison.control_audit,
            status: "incomplete",
            controlled: false,
            missing_operation_run_ids: ["run-unattributed"],
          },
        }}
        activeRunId="run-unattributed"
        onSelect={() => undefined}
        onClose={() => undefined}
      />,
    );

    expect(markup).toContain("Control evidence incomplete");
  });
});
