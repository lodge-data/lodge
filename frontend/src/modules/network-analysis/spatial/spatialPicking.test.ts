import { describe, expect, it } from "vitest";
import * as THREE from "three";

import { preferredSpatialEntityId } from "./spatialPicking";

function hit(
  distance: number,
  entityId?: string,
): THREE.Intersection<THREE.Object3D> {
  const object = new THREE.Object3D();
  if (entityId) object.userData.entityId = entityId;
  return {
    distance,
    object,
    point: new THREE.Vector3(),
  };
}

describe("preferredSpatialEntityId", () => {
  it("selects a governed part coincident with the facility shell", () => {
    expect(
      preferredSpatialEntityId(
        [hit(4, "vehicle"), hit(4.01, "front-left-wheel")],
        "vehicle",
      ),
    ).toBe("front-left-wheel");
  });

  it("keeps the facility as the fallback for its undecomposed geometry", () => {
    expect(preferredSpatialEntityId([hit(4, "vehicle")], "vehicle")).toBe(
      "vehicle",
    );
  });

  it("keeps governed overlay geometry selectable through the reference shell", () => {
    expect(
      preferredSpatialEntityId(
        [hit(4, "vehicle"), hit(4.1, "rear-wheel")],
        "vehicle",
      ),
    ).toBe("rear-wheel");
  });

  it("uses inherited entity identity and ignores unidentified intersections", () => {
    const part = new THREE.Object3D();
    part.userData.entityId = "motor";
    const mesh = new THREE.Mesh();
    part.add(mesh);

    expect(
      preferredSpatialEntityId(
        [hit(2), { ...hit(3), object: mesh }],
        "vehicle",
      ),
    ).toBe("motor");
  });
});
