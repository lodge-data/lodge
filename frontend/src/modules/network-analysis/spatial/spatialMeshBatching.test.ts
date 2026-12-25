import { describe, expect, it } from "vitest";
import * as THREE from "three";

import {
  batchStaticMeshes,
  restoreBatchedMeshes,
} from "./spatialMeshBatching";
import { applyVisualNodeBindings } from "./spatialEmbeddedEntities";

function hiddenMeshes(root: THREE.Object3D): THREE.Mesh[] {
  const hidden: THREE.Mesh[] = [];
  root.traverse((object) => {
    if (object instanceof THREE.Mesh && !object.visible) hidden.push(object);
  });
  return hidden;
}

function drawnMeshes(root: THREE.Object3D): THREE.Mesh[] {
  const drawn: THREE.Mesh[] = [];
  root.traverse((object) => {
    if (object instanceof THREE.Mesh && object.visible) drawn.push(object);
  });
  return drawn;
}

/** A tessellated CAD export: many leaf meshes over one shared material. */
function tessellatedAssembly(count: number, material = new THREE.MeshStandardMaterial()) {
  const assembly = new THREE.Group();
  assembly.name = "Assembly";
  for (let index = 0; index < count; index += 1) {
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    mesh.name = `Part_${index}`;
    mesh.position.set(index, 0, 0);
    assembly.add(mesh);
  }
  return assembly;
}

describe("spatial mesh batching", () => {
  it("collapses same-material leaf meshes to one drawn mesh", () => {
    const assembly = tessellatedAssembly(8);

    batchStaticMeshes(assembly);

    expect(drawnMeshes(assembly)).toHaveLength(1);
    expect(hiddenMeshes(assembly)).toHaveLength(8);
  });

  it("keeps every source node resolvable by name after batching", () => {
    const assembly = tessellatedAssembly(4);

    batchStaticMeshes(assembly);

    const source = assembly.children.find((child) => child.name === "Part_2");
    expect(source).toBeInstanceOf(THREE.Mesh);
    expect(source?.visible).toBe(false);
  });

  it("preserves the merged geometry in the batched root's own space", () => {
    const assembly = tessellatedAssembly(4);
    const before = new THREE.Box3().setFromObject(assembly);

    batchStaticMeshes(assembly);

    const batch = drawnMeshes(assembly)[0]!;
    const merged = new THREE.Box3().setFromObject(batch);
    expect(merged.min.toArray()).toEqual(before.min.toArray());
    expect(merged.max.toArray()).toEqual(before.max.toArray());
  });

  it("groups by material so distinct materials stay distinguishable", () => {
    const assembly = new THREE.Group();
    const gold = new THREE.MeshStandardMaterial({ color: "#cfa61f" });
    const grey = new THREE.MeshStandardMaterial({ color: "#8b8b8b" });
    [gold, gold, grey, grey].forEach((material, index) => {
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
      mesh.name = `Part_${index}`;
      assembly.add(mesh);
    });

    batchStaticMeshes(assembly);
    expect(drawnMeshes(assembly)).toHaveLength(2);
    const materials = drawnMeshes(assembly).map(
      (mesh) => (mesh.material as THREE.MeshStandardMaterial).uuid,
    );
    expect(new Set(materials)).toEqual(new Set([gold.uuid, grey.uuid]));
  });

  it("leaves governed bound nodes drawable so picking still resolves them", () => {
    const assembly = tessellatedAssembly(6);
    applyVisualNodeBindings(assembly, [
      { entity_id: "wheel-id", node_path: ["Part_3"] },
    ]);

    batchStaticMeshes(assembly);

    expect(hiddenMeshes(assembly)).toHaveLength(5);
    const bound = assembly.children.find((child) => child.name === "Part_3");
    expect(bound?.visible).toBe(true);
    expect(drawnMeshes(assembly)).toHaveLength(2);
  });

  it("protects a node whose identity came from the asset, not a binding", () => {
    // A facility GLB can carry lodgeEntityId in its own glTF extras, with no
    // binding call involved. Merging it would hand its geometry the facility's
    // identity and make the part unpickable.
    const assembly = tessellatedAssembly(6);
    const embedded = assembly.children.find(
      (child) => child.name === "Part_1",
    )!;
    embedded.userData.lodgeEntityId = "lidar-id";

    batchStaticMeshes(assembly);

    expect(embedded.visible).toBe(true);
    expect(hiddenMeshes(assembly)).toHaveLength(5);
  });

  it("protects geometry beneath an embedded node, which inherits its id", () => {
    const assembly = new THREE.Group();
    const material = new THREE.MeshStandardMaterial();
    const arm = new THREE.Group();
    arm.name = "Arm";
    arm.userData.lodgeEntityId = "arm-id";
    const link = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    link.name = "Link";
    arm.add(link);
    const body = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    const skirt = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    assembly.add(arm, body, skirt);

    batchStaticMeshes(assembly);

    expect(link.visible).toBe(true);
    expect(hiddenMeshes(assembly)).toEqual([body, skirt]);
  });
  it("does not merge meshes that own a transform other nodes depend on", () => {
    const assembly = new THREE.Group();
    const material = new THREE.MeshStandardMaterial();
    const parent = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    parent.name = "Parent";
    const child = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    child.name = "Child";
    parent.add(child);
    const sibling = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    sibling.name = "Sibling";
    assembly.add(parent, sibling);

    batchStaticMeshes(assembly);
    expect(parent.visible).toBe(true);
    expect(child.visible).toBe(false);
    expect(sibling.visible).toBe(false);
  });

  it("hands an articulated node back as real geometry", () => {
    const assembly = tessellatedAssembly(6);
    batchStaticMeshes(assembly);
    const node = assembly.children.find(
      (child) => child.name === "Part_4",
    ) as THREE.Mesh;

    expect(restoreBatchedMeshes([node])).toBe(1);
    expect(node.visible).toBe(true);
    expect(node.layers.test(new THREE.Raycaster().layers)).toBe(true);
    // The restored node plus a batch of the remaining five.
    expect(drawnMeshes(assembly)).toHaveLength(2);
  });

  it("restores every batched mesh beneath the requested subtree", () => {
    const assembly = new THREE.Group();
    const material = new THREE.MeshStandardMaterial();
    const arm = new THREE.Group();
    arm.name = "Arm";
    ["Link_0", "Link_1"].forEach((name) => {
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
      mesh.name = name;
      arm.add(mesh);
    });
    const body = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    body.name = "Body";
    const skirt = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    skirt.name = "Skirt";
    assembly.add(arm, body, skirt);

    batchStaticMeshes(assembly);
    expect(restoreBatchedMeshes([arm])).toBe(2);
    expect(arm.children.every((child) => child.visible)).toBe(true);
    expect(body.visible).toBe(false);
  });

  it("drops the batch entirely when too little is left to merge", () => {
    const assembly = tessellatedAssembly(3);
    batchStaticMeshes(assembly);
    const [first, second] = ["Part_0", "Part_1"].map(
      (name) => assembly.children.find((child) => child.name === name)!,
    );

    restoreBatchedMeshes([first!]);
    // Two survivors still merge, so the batch stands: one restored mesh plus it.
    expect(drawnMeshes(assembly)).toHaveLength(2);

    restoreBatchedMeshes([second!]);
    // A single survivor cannot merge with itself, so every mesh is drawn
    // directly and nothing is left batched.
    expect(drawnMeshes(assembly)).toHaveLength(3);
    expect(restoreBatchedMeshes([first!])).toBe(0);
  });

  it("is idempotent so a re-render cannot merge a model twice", () => {
    const assembly = tessellatedAssembly(5);

    batchStaticMeshes(assembly);
    expect(drawnMeshes(assembly)).toHaveLength(1);
    batchStaticMeshes(assembly);
    expect(drawnMeshes(assembly)).toHaveLength(1);
    expect(hiddenMeshes(assembly)).toHaveLength(5);
  });

  it("leaves a lone mesh alone rather than merging it with itself", () => {
    const assembly = tessellatedAssembly(1);

    batchStaticMeshes(assembly);
    expect(drawnMeshes(assembly)).toHaveLength(1);
    expect(hiddenMeshes(assembly)).toHaveLength(0);
  });

  it("keeps skinned meshes out of the merge", () => {
    const assembly = new THREE.Group();
    const material = new THREE.MeshStandardMaterial();
    const skinned = new THREE.SkinnedMesh(
      new THREE.BoxGeometry(1, 1, 1),
      material,
    );
    skinned.name = "Skinned";
    const first = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    const second = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), material);
    assembly.add(skinned, first, second);

    batchStaticMeshes(assembly);
    expect(skinned.visible).toBe(true);
    expect(drawnMeshes(assembly)).toHaveLength(2);
  });

  it("survives a placement clone, which deep-copies userData through JSON", () => {
    const assembly = tessellatedAssembly(4);
    batchStaticMeshes(assembly);

    expect(() => assembly.clone(true)).not.toThrow();
  });
});
