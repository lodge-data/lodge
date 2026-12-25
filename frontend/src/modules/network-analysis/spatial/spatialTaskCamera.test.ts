import { describe, expect, it } from "vitest";
import * as THREE from "three";

import { chooseTaskCameraDirection } from "./spatialTaskCamera";

describe("task camera", () => {
  it("chooses a view with clear sightlines around facility geometry", () => {
    const facility = new THREE.Group();
    const blocker = new THREE.Mesh(new THREE.BoxGeometry(4, 4, 5));
    blocker.position.set(4, -4, 2.5);
    facility.add(blocker);
    const direction = chooseTaskCameraDirection({
      bounds: new THREE.Box3(
        new THREE.Vector3(-2, -2, -1),
        new THREE.Vector3(2, 2, 3),
      ),
      entityObjects: new Map(),
      facility,
      trajectories: [
        {
          entity_id: "robot-1",
          samples: [
            { offset_seconds: 0, position_m: [0, 0, 0] },
            { offset_seconds: 1, position_m: [0, 1, 0] },
          ],
        },
      ],
    });

    expect(direction.equals(new THREE.Vector3(0.7, -0.7, 1))).toBe(false);
  });
});
