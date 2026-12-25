import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { OperationRunSummary } from "@/modules/approvals/api";
import { EntityActionHistory } from "./EntityActionHistory";
import { worldSnapshotId } from "./entityActionHistoryModel";

function run(
  result?: Record<string, unknown>,
  id = "run-1",
): OperationRunSummary {
  return {
    id,
    project_id: "project-1",
    operation_type_id: "operation-1",
    target_entity_id: "entity-1",
    status: "succeeded",
    parameters: {},
    result,
    error: null,
    proposed_by: null,
    proposed_by_kind: "system",
    project_branch_id: null,
    created_at: "2026-08-23T08:00:00Z",
    operation_name: "retrieve_object",
    operation_display_name: "Retrieve object",
    target_entity_name: "Robot",
    proposed_by_display_name: null,
  };
}

describe("EntityActionHistory", () => {
  it("offers immutable world comparison only when a run cites its snapshot", () => {
    const markup = renderToStaticMarkup(
      <EntityActionHistory
        runs={[
          run({
            resource_task: {
              roles: [],
              governed_driver: { world_snapshot_id: "snapshot-1" },
            },
          }),
        ]}
        projectId="project-1"
        onCompareWorldSnapshot={() => undefined}
      />,
    );

    expect(markup).toContain("Compare Retrieve object with its input world");
    expect(markup).toContain("Retrieve object");
    expect(worldSnapshotId({ world_snapshot_id: "snapshot-2" })).toBe(
      "snapshot-2",
    );
  });

  it("does not manufacture a comparison control for unrelated results", () => {
    const markup = renderToStaticMarkup(
      <EntityActionHistory runs={[run({ count: 1 })]} projectId="project-1" />,
    );

    expect(markup).not.toContain("input world");
    expect(worldSnapshotId({ world_snapshot_id: 42 })).toBeNull();
  });

  it("offers shared-timeline replay for a validated spatial outcome", () => {
    const markup = renderToStaticMarkup(
      <EntityActionHistory
        runs={[
          run({
            resource_task: {
              external_task: {
                world_snapshot_id: "snapshot-1",
                spatial_outcome: {
                  schema: "lodge.spatial-outcome.v1",
                  frame_entity_id: "room-1",
                  duration_seconds: 1,
                  trajectories: [
                    {
                      entity_id: "robot-1",
                      samples: [
                        { offset_seconds: 0, position_m: [0, 0, 0] },
                        { offset_seconds: 1, position_m: [1, 0, 0] },
                      ],
                    },
                  ],
                },
              },
            },
          }),
        ]}
        projectId="project-1"
        onReplaySpatialOutcome={() => undefined}
      />,
    );

    expect(markup).toContain("Replay Retrieve object in Spatial view");
    expect(markup).not.toContain(
      "Compare Retrieve object with its input world",
    );
  });

  it("offers replay for governed articulated spatial evidence", () => {
    const markup = renderToStaticMarkup(
      <EntityActionHistory
        runs={[
          run({
            resource_task: {
              external_task: {
                world_snapshot_id: "snapshot-1",
                spatial_outcome: {
                  schema: "lodge.spatial-outcome.v2",
                  frame_entity_id: "room-1",
                  duration_seconds: 1,
                  trajectories: [
                    {
                      entity_id: "robot-1",
                      samples: [
                        { offset_seconds: 0, position_m: [0, 0, 0] },
                        { offset_seconds: 1, position_m: [1, 0, 0] },
                      ],
                    },
                  ],
                  articulations: [
                    {
                      entity_id: "robot-1",
                      nodes: [
                        {
                          node_path: ["robot", "left_arm"],
                          samples: [
                            {
                              offset_seconds: 0,
                              position_m: [0, 0, 0],
                              orientation_quaternion_xyzw: [0, 0, 0, 1],
                            },
                            {
                              offset_seconds: 1,
                              position_m: [0, 0.2, 0],
                              orientation_quaternion_xyzw: [0, 0, 0, 1],
                            },
                          ],
                        },
                      ],
                    },
                  ],
                },
              },
            },
          }),
        ]}
        projectId="project-1"
        onReplaySpatialOutcome={() => undefined}
      />,
    );

    expect(markup).toContain("Replay Retrieve object in Spatial view");
  });

  it("offers bounded alternate-future selection for one immutable world", () => {
    const result = {
      resource_task: {
        external_task: {
          world_snapshot_id: "snapshot-1",
          spatial_outcome: {
            schema: "lodge.spatial-outcome.v1",
            frame_entity_id: "room-1",
            duration_seconds: 1,
            trajectories: [
              {
                entity_id: "robot-1",
                samples: [
                  { offset_seconds: 0, position_m: [0, 0, 0] },
                  { offset_seconds: 1, position_m: [1, 0, 0] },
                ],
              },
            ],
          },
        },
      },
    };
    const markup = renderToStaticMarkup(
      <EntityActionHistory
        runs={[run(result, "run-1"), run(result, "run-2")]}
        projectId="project-1"
        onCompareSpatialOutcomes={() => undefined}
      />,
    );

    expect(markup).toContain("Select 2–4 outcomes from one world");
    expect(markup.match(/type="checkbox"/g)).toHaveLength(2);
    expect(markup).toContain("Compare 0");
  });

  it("names who ran an outcome that executed without review", () => {
    const markup = renderToStaticMarkup(
      <EntityActionHistory
        runs={[
          {
            ...run(),
            proposed_by_display_name: "Ana Proposer",
            executed_by_display_name: "Cy Runner",
          },
        ]}
        projectId="project-1"
      />,
    );

    expect(markup).toContain("Cy Runner");
    expect(markup).not.toContain("Ana Proposer");
  });

  it("names the proposer when no executor is known", () => {
    const markup = renderToStaticMarkup(
      <EntityActionHistory
        runs={[{ ...run(), proposed_by_display_name: "Ana Proposer" }]}
        projectId="project-1"
      />,
    );

    expect(markup).toContain("Ana Proposer");
  });
});
