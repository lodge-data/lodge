import { describe, expect, it } from "vitest";

import type { OperationRunSummary } from "@/modules/approvals/api";
import {
  parseSpatialOutcome,
  spatialOutcomePlacements,
  spatialOutcomeReplay,
  spatialOutcomeVisualState,
  type SpatialOutcome,
} from "./spatialOutcome";
import type { SpatialEntityPlacement } from "./spatialPlacements";

const outcome: SpatialOutcome = {
  schema: "lodge.spatial-outcome.v1",
  frame_entity_id: "room-1",
  duration_seconds: 2,
  trajectories: [
    {
      entity_id: "robot-1",
      samples: [
        {
          offset_seconds: 0,
          position_m: [0, 0, 0],
          orientation_quaternion_xyzw: [0, 0, 0, 1],
        },
        {
          offset_seconds: 2,
          position_m: [2, 0, 0],
          orientation_quaternion_xyzw: [0, 0, 1, 0],
        },
      ],
    },
  ],
};

function run(result: Record<string, unknown>): OperationRunSummary {
  return {
    id: "run-1",
    project_id: "project-1",
    operation_type_id: "operation-1",
    target_entity_id: "robot-1",
    status: "succeeded",
    parameters: {},
    result,
    error: null,
    proposed_by: null,
    proposed_by_kind: "system",
    project_branch_id: null,
    created_at: "2026-08-25T08:00:00Z",
    operation_name: "h1_route",
    operation_display_name: "H1 aisle route",
    target_entity_name: "Robot",
    proposed_by_display_name: null,
  };
}

describe("spatial operation outcomes", () => {
  it("reads only the normalized external-task outcome", () => {
    const operation = run({
      resource_task: {
        external_task: {
          world_snapshot_id: "snapshot-1",
          spatial_outcome: outcome,
          result: { spatial_outcome: { ...outcome, duration_seconds: 99 } },
        },
      },
    });

    expect(spatialOutcomeReplay(operation)).toMatchObject({
      snapshotId: "snapshot-1",
      label: "H1 aisle route",
      outcome: { duration_seconds: 2 },
    });
  });

  it("interpolates the simulated entity without changing the baseline", () => {
    const baseline: SpatialEntityPlacement[] = [
      {
        id: "placement-1",
        entity_id: "robot-1",
        canonical_name: "Robot",
        entity_type: "mobile_robot",
        position: [0, 0, 0],
        orientation_degrees: [0, 0, 0],
        geometry: { kind: "box", dimensions_m: [1, 1, 1] },
        render_mode: "overlay_and_reconstruction",
        frame_path_entity_ids: ["room-1", "robot-1"],
        observed_at: null,
        confidence: 1,
        color: null,
        icon: null,
      },
    ];

    const candidate = spatialOutcomePlacements(baseline, outcome, 1);

    expect(candidate[0]!.position).toEqual([1, 0, 0]);
    expect(candidate[0]!.orientation_degrees[2]).toBeCloseTo(90);
    expect(baseline[0]!.position).toEqual([0, 0, 0]);
  });

  it("rejects raw or incomplete provider claims", () => {
    expect(
      spatialOutcomeReplay(
        run({ resource_task: { external_task: { result: outcome } } }),
      ),
    ).toBeNull();
  });

  it("bounds stored provider claims before rendering", () => {
    expect(
      parseSpatialOutcome({
        ...outcome,
        trajectories: [
          {
            ...outcome.trajectories[0],
            samples: [
              outcome.trajectories[0]!.samples[0],
              { offset_seconds: 2, position_m: [1_000_001, 0, 0] },
            ],
          },
        ],
      }),
    ).toBeNull();
  });

  it("interpolates equivalent sign-flipped quaternions without a zero vector", () => {
    const signFlipped = {
      ...outcome,
      trajectories: [
        {
          ...outcome.trajectories[0],
          samples: [
            {
              offset_seconds: 0,
              position_m: [0, 0, 0] as [number, number, number],
              orientation_quaternion_xyzw: [0, 0, 0, 1] as [
                number,
                number,
                number,
                number,
              ],
            },
            {
              offset_seconds: 2,
              position_m: [2, 0, 0] as [number, number, number],
              orientation_quaternion_xyzw: [0, 0, 0, -1] as [
                number,
                number,
                number,
                number,
              ],
            },
          ],
        },
      ],
    };

    const placement = spatialOutcomePlacements(
      [
        {
          id: "placement-1",
          entity_id: "robot-1",
          canonical_name: "Robot",
          entity_type: "mobile_robot",
          position: [0, 0, 0],
          orientation_degrees: [0, 0, 0],
          geometry: { kind: "box", dimensions_m: [1, 1, 1] },
          render_mode: "overlay_and_reconstruction",
          frame_path_entity_ids: ["room-1", "robot-1"],
          observed_at: null,
          confidence: 1,
          color: null,
          icon: null,
        },
      ],
      signFlipped,
      1,
    )[0]!;

    expect(placement.orientation_degrees.every(Number.isFinite)).toBe(true);
    expect(placement.orientation_degrees).toEqual([0, 0, 0]);
  });

  it("parses and interpolates governed articulated, sensor, and contact evidence", () => {
    const visualOutcome = parseSpatialOutcome({
      ...outcome,
      schema: "lodge.spatial-outcome.v2",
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
                  offset_seconds: 2,
                  position_m: [0, 0.2, 0],
                  orientation_quaternion_xyzw: [0, 0, 1, 0],
                },
              ],
            },
          ],
        },
      ],
      sensor_views: [
        {
          observer_entity_id: "robot-1",
          local_forward_xyz: [1, 0, 0],
          samples: [
            {
              offset_seconds: 0,
              position_m: [0, 0, 1],
              orientation_quaternion_xyzw: [0, 0, 0, 1],
              horizontal_field_of_view_degrees: 60,
              vertical_field_of_view_degrees: 40,
              range_m: 2,
            },
            {
              offset_seconds: 2,
              position_m: [2, 0, 1],
              orientation_quaternion_xyzw: [0, 0, 0, 1],
              horizontal_field_of_view_degrees: 80,
              vertical_field_of_view_degrees: 60,
              range_m: 4,
            },
          ],
        },
      ],
      contacts: [
        {
          offset_seconds: 1,
          entity_ids: ["robot-1", "table-1"],
          position_m: [1, 0, 0],
          normal_xyz: [0, 0, 1],
          impulse_newton_seconds: 2,
          kind: "contact",
        },
      ],
    });

    expect(visualOutcome).not.toBeNull();
    const visualState = spatialOutcomeVisualState(visualOutcome!, 1.1);
    expect(visualState?.articulations[0]?.nodes[0]?.reference_sample).toEqual({
      offset_seconds: 0,
      position_m: [0, 0, 0],
      orientation_quaternion_xyzw: [0, 0, 0, 1],
    });
    expect(visualState?.articulations[0]?.nodes[0]?.samples[0]).toMatchObject({
      offset_seconds: 1.1,
      position_m: [0, 0.11000000000000001, 0],
    });
    expect(visualState?.sensor_views[0]?.sample).toMatchObject({
      position_m: [1.1, 0, 1],
      horizontal_field_of_view_degrees: 71,
      range_m: 3.1,
    });
    expect(visualState?.contacts).toHaveLength(1);
    expect(spatialOutcomeVisualState(visualOutcome!, 1.3)?.contacts).toEqual(
      [],
    );
  });

  it("does not accept visual evidence on the legacy schema", () => {
    expect(parseSpatialOutcome({ ...outcome, contacts: [] })).toBeNull();
  });

  it("rejects malformed visual evidence before rendering", () => {
    expect(
      parseSpatialOutcome({
        ...outcome,
        schema: "lodge.spatial-outcome.v2",
        articulations: [
          {
            entity_id: "robot-1",
            nodes: [
              {
                node_path: [".."],
                samples: outcome.trajectories[0]!.samples,
              },
            ],
          },
        ],
      }),
    ).toBeNull();

    expect(
      parseSpatialOutcome({
        ...outcome,
        schema: "lodge.spatial-outcome.v2",
        contacts: [
          {
            offset_seconds: 1,
            entity_ids: ["robot-1", "table-1"],
            position_m: [1, 0, 0],
            normal_xyz: [0, 0, 2],
            kind: "collision",
          },
        ],
      }),
    ).toBeNull();

    expect(
      parseSpatialOutcome({
        ...outcome,
        schema: "lodge.spatial-outcome.v2",
        contacts: [
          {
            offset_seconds: 1,
            entity_ids: ["robot-1", "robot-1"],
            position_m: [1, 0, 0],
            kind: "contact",
          },
        ],
      }),
    ).toBeNull();
  });
});
