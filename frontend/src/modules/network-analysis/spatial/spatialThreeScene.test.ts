import { describe, expect, it } from "vitest";
import * as THREE from "three";

import {
  boxObject,
  loadGlb,
  prepareMesh,
  trajectoryFocusBounds,
  visibleWorldBounds,
  visibleWorldObjects,
} from "./spatialThreeScene";
import type { SpatialEntityPlacement } from "./spatialPlacements";

const proposedBox: SpatialEntityPlacement = {
  id: "transform-1",
  entity_id: "camera-1",
  canonical_name: "Proposed camera",
  entity_type: "sensor",
  position: [0, 0, 1],
  orientation_degrees: [0, 0, 0],
  geometry: { kind: "box", dimensions_m: [0.2, 0.1, 0.1] },
  render_mode: "overlay_and_reconstruction",
  frame_path_entity_ids: ["camera-1", "vehicle-1"],
  observed_at: null,
  confidence: 0.8,
  assurance: {
    status: "proposed",
    geometry_fidelity: "parametric_envelope",
    geometry_review_status: "accepted",
    placement_review_status: "proposed",
    placement_evidence: "projection_only",
  },
  color: null,
  icon: null,
};

function emptySceneGlb(): ArrayBuffer {
  const source = JSON.stringify({
    asset: { version: "2.0" },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [{ name: "Robot" }],
  });
  const padded = source.padEnd(Math.ceil(source.length / 4) * 4, " ");
  const bytes = new ArrayBuffer(20 + padded.length);
  const view = new DataView(bytes);
  view.setUint32(0, 0x46546c67, true);
  view.setUint32(4, 2, true);
  view.setUint32(8, bytes.byteLength, true);
  view.setUint32(12, padded.length, true);
  view.setUint32(16, 0x4e4f534a, true);
  new Uint8Array(bytes, 20).set(new TextEncoder().encode(padded));
  return bytes;
}

describe("spatial GLB loading", () => {
  it("keeps placement on an outer root and converts glTF Y-up to Lodge Z-up", async () => {
    const entityRoot = await loadGlb(emptySceneGlb());
    const contentRoot = entityRoot.children[0];

    expect(contentRoot?.userData.lodgeGltfContentRoot).toBe(true);
    expect(contentRoot?.rotation.x).toBeCloseTo(Math.PI / 2);
    expect(contentRoot?.children[0]?.name).toBe("Robot");
  });

  it("excludes hidden display layers from fitting and picking", () => {
    const world = new THREE.Group();
    const hidden = new THREE.Mesh(new THREE.BoxGeometry(100, 100, 100));
    hidden.visible = false;
    const visible = new THREE.Mesh(new THREE.BoxGeometry(2, 4, 6));
    visible.position.set(10, 20, 30);
    world.add(hidden, visible);

    expect(visibleWorldObjects(world)).toEqual([visible]);
    expect(
      visibleWorldBounds(world).getSize(new THREE.Vector3()).toArray(),
    ).toEqual([2, 4, 6]);
    expect(
      visibleWorldBounds(world).getCenter(new THREE.Vector3()).toArray(),
    ).toEqual([10, 20, 30]);
  });

  it("frames an active task from its entity and persisted trajectory", () => {
    const robot = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 2));
    robot.position.set(2, 3, 1);
    const bounds = trajectoryFocusBounds(new Map([["robot-1", robot]]), [
      {
        entity_id: "robot-1",
        samples: [
          { offset_seconds: 0, position_m: [2, 3, 0] },
          { offset_seconds: 4, position_m: [8, 5, 0] },
        ],
      },
    ]);

    expect(bounds.containsPoint(new THREE.Vector3(1.5, 2.5, 0))).toBe(true);
    expect(bounds.containsPoint(new THREE.Vector3(8, 5, 2))).toBe(true);
    expect(bounds.getSize(new THREE.Vector3()).length()).toBeGreaterThan(12);
  });
});

describe("spatial placement assurance rendering", () => {
  it("renders a proposed envelope as a translucent outlined proxy", () => {
    const object = boxObject(proposedBox);
    const mesh = object.children.find(
      (child): child is THREE.Mesh => child instanceof THREE.Mesh,
    );

    expect(object).toBeInstanceOf(THREE.Group);
    expect(mesh).toBeDefined();
    expect((mesh?.material as THREE.MeshStandardMaterial).opacity).toBe(0.58);
    expect((mesh?.material as THREE.MeshStandardMaterial).depthWrite).toBe(
      false,
    );
    expect(
      object.children.some((child) => child instanceof THREE.LineSegments),
    ).toBe(true);
  });

  it("visually marks a proposed source mesh without replacing its geometry", () => {
    const root = new THREE.Group();
    const mesh = new THREE.Mesh(
      new THREE.BoxGeometry(1, 1, 1),
      new THREE.MeshStandardMaterial({ color: "#ffffff" }),
    );
    root.add(mesh);

    prepareMesh(root, proposedBox.entity_id, true, null, true);

    expect(root.children).toEqual([mesh]);
    expect((mesh.material as THREE.MeshStandardMaterial).opacity).toBe(0.66);
    expect((mesh.material as THREE.MeshStandardMaterial).depthWrite).toBe(
      false,
    );
  });
});


describe("prepareMesh material scope", () => {
  it("shares one prepared material across an entity's meshes", () => {
    // A vendor CAD assembly reaches one material over tens of thousands of
    // meshes; cloning per mesh would defeat batching for the whole model.
    const root = new THREE.Group();
    const source = new THREE.MeshStandardMaterial();
    const meshes = [0, 1, 2].map(() => {
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(), source);
      root.add(mesh);
      return mesh;
    });

    prepareMesh(root, "facility-1", false);

    const materials = new Set(meshes.map((mesh) => mesh.material));
    expect(materials.size).toBe(1);
    expect([...materials][0]).not.toBe(source);
  });

  it("does not share a material between two entities in one asset", () => {
    // Dependency emphasis dims a neighbourhood by mutating materials, so two
    // entities sharing one instance could not be emphasized apart.
    const root = new THREE.Group();
    const source = new THREE.MeshStandardMaterial();
    const facilityPart = new THREE.Mesh(new THREE.BoxGeometry(), source);
    const embedded = new THREE.Mesh(new THREE.BoxGeometry(), source);
    embedded.userData.lodgeEntityId = "wheel-1";
    root.add(facilityPart, embedded);

    prepareMesh(root, "facility-1", false);

    expect(embedded.material).not.toBe(facilityPart.material);
  });
});
