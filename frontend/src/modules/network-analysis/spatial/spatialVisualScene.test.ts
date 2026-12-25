import * as THREE from "three";
import { describe, expect, it } from "vitest";

import type { SpatialVisualState } from "./spatialVisualOutcome";
import {
  applyArticulatedVisualState,
  replaceSpatialVisualOverlay,
} from "./spatialVisualScene";

const articulationState: SpatialVisualState = {
  articulations: [
    {
      entity_id: "robot-1",
      nodes: [
        {
          node_path: ["robot", "arm"],
          reference_sample: {
            offset_seconds: 0,
            position_m: [0.25, 0.5, 0.75],
            orientation_quaternion_xyzw: [0, 0, 0, 1],
          },
          samples: [
            {
              offset_seconds: 1,
              position_m: [1, 2, 3],
              orientation_quaternion_xyzw: [0, 0, 1, 0],
            },
          ],
        },
      ],
    },
  ],
  sensor_views: [],
  contacts: [],
};

describe("spatial visual scene", () => {
  it("applies and resets local articulated node poses", () => {
    const entity = new THREE.Group();
    const robot = new THREE.Group();
    const arm = new THREE.Group();
    robot.name = "robot";
    arm.name = "arm";
    arm.position.set(0.25, 0.5, 0.75);
    robot.add(arm);
    entity.add(robot);

    expect(
      applyArticulatedVisualState(
        new Map([["robot-1", entity]]),
        articulationState,
      ),
    ).toEqual([]);
    expect(arm.position.toArray()).toEqual([1, 2, 3]);
    expect(arm.quaternion.toArray()).toEqual([0, 0, 1, 0]);

    applyArticulatedVisualState(new Map([["robot-1", entity]]), null);
    expect(arm.position.toArray()).toEqual([0.25, 0.5, 0.75]);
    expect(arm.quaternion.toArray()).toEqual([0, 0, 0, 1]);
  });

  it("reports unresolved governed entity and node identities", () => {
    expect(applyArticulatedVisualState(new Map(), articulationState)).toEqual([
      "robot-1",
    ]);
    expect(
      applyArticulatedVisualState(
        new Map([["robot-1", new THREE.Group()]]),
        articulationState,
      ),
    ).toEqual(["robot-1:robot/arm"]);
  });

  it("replays root-relative Z-up poses through a nested Y-up GLB hierarchy", () => {
    const entity = new THREE.Group();
    entity.position.set(10, 0, 0);
    const content = new THREE.Group();
    content.rotation.x = Math.PI / 2;
    content.userData.lodgeGltfContentRoot = true;
    const robot = new THREE.Group();
    robot.name = "robot";
    const arm = new THREE.Group();
    arm.name = "arm";
    robot.add(arm);
    content.add(robot);
    entity.add(content);

    const state: SpatialVisualState = {
      articulations: [
        {
          entity_id: "robot-1",
          nodes: [
            {
              node_path: ["robot"],
              reference_sample: {
                offset_seconds: 0,
                position_m: [0, 0, 0],
                orientation_quaternion_xyzw: [0, 0, 0, 1],
              },
              samples: [
                {
                  offset_seconds: 1,
                  position_m: [1, 0, 0],
                  orientation_quaternion_xyzw: [0, 0, 0, 1],
                },
              ],
            },
            {
              node_path: ["robot", "arm"],
              reference_sample: {
                offset_seconds: 0,
                position_m: [0, 0, 0],
                orientation_quaternion_xyzw: [0, 0, 0, 1],
              },
              samples: [
                {
                  offset_seconds: 1,
                  position_m: [1, 2, 3],
                  orientation_quaternion_xyzw: [0, 0, 0, 1],
                },
              ],
            },
          ],
        },
      ],
      sensor_views: [],
      contacts: [],
    };

    expect(
      applyArticulatedVisualState(new Map([["robot-1", entity]]), state),
    ).toEqual([]);
    entity.updateWorldMatrix(true, true);
    expect(robot.getWorldPosition(new THREE.Vector3()).toArray()).toEqual([
      11, 0, 0,
    ]);
    expect(arm.getWorldPosition(new THREE.Vector3()).toArray()).toEqual([
      11, 2, 3,
    ]);
  });

  it("preserves an exported bind pose that already carries a basis node", () => {
    const entity = new THREE.Group();
    const content = new THREE.Group();
    content.rotation.x = Math.PI / 2;
    content.userData.lodgeGltfContentRoot = true;
    const world = new THREE.Group();
    world.name = "World";
    world.rotation.x = -Math.PI / 2;
    const robot = new THREE.Group();
    robot.name = "h1";
    const pelvis = new THREE.Group();
    pelvis.name = "pelvis";
    robot.add(pelvis);
    world.add(robot);
    content.add(world);
    entity.add(content);
    entity.updateWorldMatrix(true, true);
    const originalPosition = pelvis.getWorldPosition(new THREE.Vector3());
    const originalQuaternion = pelvis.getWorldQuaternion(
      new THREE.Quaternion(),
    );

    const state: SpatialVisualState = {
      articulations: [
        {
          entity_id: "robot-1",
          nodes: [
            {
              node_path: ["World", "h1", "pelvis"],
              reference_sample: {
                offset_seconds: 0,
                position_m: [0, 0, 0],
                orientation_quaternion_xyzw: [0, 0, 0, 1],
              },
              samples: [
                {
                  offset_seconds: 0,
                  position_m: [0, 0, 0],
                  orientation_quaternion_xyzw: [0, 0, 0, 1],
                },
              ],
            },
          ],
        },
      ],
      sensor_views: [],
      contacts: [],
    };

    expect(
      applyArticulatedVisualState(new Map([["robot-1", entity]]), state),
    ).toEqual([]);
    entity.updateWorldMatrix(true, true);
    expect(
      pelvis.getWorldPosition(new THREE.Vector3()).distanceTo(originalPosition),
    ).toBeLessThan(1e-9);
    expect(
      1 -
        Math.abs(
          pelvis
            .getWorldQuaternion(new THREE.Quaternion())
            .dot(originalQuaternion),
        ),
    ).toBeLessThan(1e-9);
  });

  it("uses governed link translation instead of the exporter bind translation", () => {
    const entity = new THREE.Group();
    const content = new THREE.Group();
    content.userData.lodgeGltfContentRoot = true;
    const pelvis = new THREE.Group();
    pelvis.name = "pelvis";
    content.add(pelvis);
    entity.add(content);

    const state: SpatialVisualState = {
      articulations: [
        {
          entity_id: "robot-1",
          nodes: [
            {
              node_path: ["pelvis"],
              reference_sample: {
                offset_seconds: 0,
                position_m: [0, 0, 1.02],
                orientation_quaternion_xyzw: [0, 0, 0, 1],
              },
              samples: [
                {
                  offset_seconds: 0,
                  position_m: [0, 0, 1.02],
                  orientation_quaternion_xyzw: [0, 0, 0, 1],
                },
              ],
            },
          ],
        },
      ],
      sensor_views: [],
      contacts: [],
    };

    expect(
      applyArticulatedVisualState(new Map([["robot-1", entity]]), state),
    ).toEqual([]);
    entity.updateWorldMatrix(true, true);
    expect(pelvis.getWorldPosition(new THREE.Vector3()).z).toBeCloseTo(1.02);
  });

  it("renders inspectable sensor and contact evidence and replaces it cleanly", () => {
    const world = new THREE.Group();
    const state: SpatialVisualState = {
      articulations: [],
      sensor_views: [
        {
          observer_entity_id: "camera-1",
          local_forward_xyz: [1, 0, 0],
          sample: {
            offset_seconds: 1,
            position_m: [1, 2, 3],
            orientation_quaternion_xyzw: [0, 0, 0, 1],
            horizontal_field_of_view_degrees: 60,
            vertical_field_of_view_degrees: 40,
            range_m: 5,
          },
        },
      ],
      contacts: [
        {
          offset_seconds: 1,
          entity_ids: ["robot-1", "table-1"],
          position_m: [2, 3, 4],
          normal_xyz: [0, 0, 1],
          impulse_newton_seconds: 4,
          kind: "collision",
        },
      ],
    };

    const overlay = replaceSpatialVisualOverlay(world, null, state);
    expect(world.children).toEqual([overlay]);
    expect(overlay?.children).toHaveLength(2);
    expect(overlay?.children[0]?.userData.entityId).toBe("camera-1");
    expect(overlay?.children[1]?.userData.entityId).toBe("robot-1");

    expect(replaceSpatialVisualOverlay(world, overlay, null)).toBeNull();
    expect(world.children).toEqual([]);
  });
});
