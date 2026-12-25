import { describe, expect, it } from "vitest";
import * as THREE from "three";

import {
  applyVisualNodeBindings,
  isEmbeddedSpatialEntity,
  prepareSpatialEntityIdentity,
  registerEmbeddedSpatialEntities,
} from "./spatialEmbeddedEntities";

describe("embedded spatial entities", () => {
  it("applies exact governed node paths before identity inheritance", () => {
    const assembly = new THREE.Group();
    const chassis = new THREE.Group();
    const camera = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1));
    chassis.name = "Chassis";
    camera.name = "Camera";
    chassis.add(camera);
    assembly.add(chassis);

    applyVisualNodeBindings(assembly, [
      { entity_id: "camera-id", node_path: ["Chassis", "Camera"] },
    ]);
    prepareSpatialEntityIdentity(assembly, "vehicle-id");

    expect(chassis.userData.entityId).toBe("vehicle-id");
    expect(camera.userData.entityId).toBe("camera-id");
  });

  it("fails closed when a governed node path is absent", () => {
    const assembly = new THREE.Group();
    expect(() =>
      applyVisualNodeBindings(assembly, [
        { entity_id: "camera-id", node_path: ["Missing"] },
      ]),
    ).toThrow(/unavailable/);
  });

  it("keeps a full-scene entity identity on its complete subtree", () => {
    const facility = new THREE.Group();
    const refrigerator = new THREE.Group();
    const door = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1));
    refrigerator.userData.lodgeEntityId = "refrigerator-id";
    refrigerator.add(door);
    facility.add(refrigerator);

    prepareSpatialEntityIdentity(facility, "facility-id");
    const objects = new Map<string, THREE.Object3D>();
    registerEmbeddedSpatialEntities(objects, facility, "facility-id");

    expect(facility.userData.entityId).toBe("facility-id");
    expect(refrigerator.userData.entityId).toBe("refrigerator-id");
    expect(door.userData.entityId).toBe("refrigerator-id");
    expect(objects.get("refrigerator-id")).toBe(refrigerator);
    expect(isEmbeddedSpatialEntity(refrigerator)).toBe(true);
  });

  it("registers only the highest node for one embedded entity", () => {
    const facility = new THREE.Group();
    const appliance = new THREE.Group();
    const repeated = new THREE.Group();
    appliance.userData.lodgeEntityId = "appliance-id";
    repeated.userData.lodgeEntityId = "appliance-id";
    appliance.add(repeated);
    facility.add(appliance);

    prepareSpatialEntityIdentity(facility, "facility-id");
    const objects = new Map<string, THREE.Object3D>();
    registerEmbeddedSpatialEntities(objects, facility, "facility-id");

    expect(objects.get("appliance-id")).toBe(appliance);
    expect(isEmbeddedSpatialEntity(repeated)).toBe(false);
  });
});
