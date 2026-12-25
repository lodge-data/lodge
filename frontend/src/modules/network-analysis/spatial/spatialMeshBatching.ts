import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { defineSourceText } from "@/lib/i18n";

import { hasEmbeddedEntityId } from "./spatialEmbeddedEntities";

/**
 * Vendor CAD arrives tessellated rather than assembled: one governed Husky
 * export carries 35,048 nodes and 35,083 single-primitive meshes over a single
 * material, which costs a draw call per node in both the colour and the shadow
 * pass. Merging the geometry that shares a material collapses that to one draw
 * call per material.
 *
 * Source meshes keep their name, transform and place in the hierarchy so
 * governed node paths still resolve; they are only hidden, which removes them
 * from `projectObject` and therefore from every pass. Articulated replay hands
 * a subtree back with `restoreBatchedMeshes` when it needs to move real nodes.
 *
 * Only geometry that inherits the batched root's identity merges, so a node
 * carrying its own governed entity id stays a mesh of its own and remains
 * separately pickable.
 *
 * `THREE.BatchedMesh` would express this more directly, with per-instance
 * visibility and a raycast that reports which instance was hit. It is not used
 * because `WebGLRenderer` falls back to a per-instance draw loop wherever
 * `WEBGL_multi_draw` is missing, which would leave exactly the browsers that
 * need this fix most still issuing 35,000 draw calls. A merge is unconditional.
 */

const BATCHED_SOURCE_KEY = "lodgeBatchedSource";

interface SpatialMeshBatch {
  mesh: THREE.Mesh;
  sources: THREE.Mesh[];
}

/**
 * `Object3D.copy` deep-clones `userData` through JSON, so object references
 * cannot live there. The registry is keyed on the batched root instead.
 */
const batchRegistry = new WeakMap<THREE.Object3D, SpatialMeshBatch[]>();

/**
 * Only leaf meshes merge. A mesh with children owns a transform those children
 * depend on, and skinning, instancing and morph targets are each evaluated per
 * mesh, so none of them survive a merge into a shared buffer.
 */
function isMergeable(object: THREE.Object3D): object is THREE.Mesh {
  if (
    !(object instanceof THREE.Mesh) ||
    object instanceof THREE.SkinnedMesh ||
    object instanceof THREE.InstancedMesh ||
    object.children.length > 0 ||
    !object.visible ||
    Array.isArray(object.material) ||
    !object.geometry.getAttribute("position")
  )
    return false;
  for (const _ in object.geometry.morphAttributes) return false;
  return true;
}

/**
 * The merged mesh hangs off `root` and so inherits its identity. A source that
 * resolves to a different entity would lose that identity in the merge, so it
 * is left drawable.
 */
function inheritsRootIdentity(mesh: THREE.Mesh, root: THREE.Object3D): boolean {
  let candidate: THREE.Object3D | null = mesh;
  while (candidate && candidate !== root) {
    if (hasEmbeddedEntityId(candidate)) return false;
    candidate = candidate.parent;
  }
  return true;
}

/**
 * `mergeGeometries` requires every input to agree on its attribute set and on
 * whether it is indexed, so geometries that disagree group separately instead
 * of failing the merge.
 */
function groupKey(mesh: THREE.Mesh): string {
  const attributes = Object.keys(mesh.geometry.attributes).sort().join(",");
  const material = mesh.material as THREE.Material;
  return `${material.uuid}|${attributes}|${mesh.geometry.index ? "indexed" : "flat"}`;
}

function unbatch(source: THREE.Mesh): void {
  source.visible = true;
  source.layers.enable(0);
  delete source.userData[BATCHED_SOURCE_KEY];
}

function mergeGroup(
  root: THREE.Object3D,
  sources: readonly THREE.Mesh[],
): THREE.Mesh | null {
  const rootInverse = root.matrixWorld.clone().invert();
  const local = new THREE.Matrix4();
  const geometries = sources.map((source) => {
    local.multiplyMatrices(rootInverse, source.matrixWorld);
    return source.geometry.clone().applyMatrix4(local);
  });
  const merged = mergeGeometries(geometries, false);
  geometries.forEach((geometry) => geometry.dispose());
  if (!merged) return null;
  const material = sources[0]!.material as THREE.Material;
  const mesh = new THREE.Mesh(merged, material);
  mesh.name = `Lodge batched geometry ${material.uuid}`;
  root.add(mesh);
  sources.forEach((source) => {
    source.visible = false;
    // Hidden meshes are still raycast, and the batch already covers them.
    source.layers.disableAll();
    source.userData[BATCHED_SOURCE_KEY] = true;
  });
  return mesh;
}

/**
 * Merge leaf geometry under `root` into one mesh per material. Runs once per
 * loaded object: placements batch their own clone rather than the shared
 * template, because visual-node bindings are stamped per placement and decide
 * what may merge.
 */
export function batchStaticMeshes(root: THREE.Object3D): void {
  if (batchRegistry.has(root)) return;
  root.updateMatrixWorld(true);
  const groups = new Map<string, THREE.Mesh[]>();
  root.traverse((object) => {
    if (!isMergeable(object) || !inheritsRootIdentity(object, root)) return;
    const key = groupKey(object);
    const group = groups.get(key);
    if (group) group.push(object);
    else groups.set(key, [object]);
  });

  const batches: SpatialMeshBatch[] = [];
  groups.forEach((sources) => {
    if (sources.length < 2) return;
    const mesh = mergeGroup(root, sources);
    if (mesh) batches.push({ mesh, sources });
  });
  if (batches.length > 0) batchRegistry.set(root, batches);
}

/**
 * True while this mesh's geometry is represented by a merged batch. Such a mesh
 * is hidden and off every render list, so per-mesh work on it has no effect.
 */
export function isBatchedSourceMesh(object: THREE.Object3D): boolean {
  return object.userData[BATCHED_SOURCE_KEY] === true;
}

/** Drop a batch's merged mesh and re-merge the sources still hidden by it. */
function rebuild(root: THREE.Object3D, batch: SpatialMeshBatch): void {
  root.remove(batch.mesh);
  batch.mesh.geometry.dispose();
  if (batch.sources.length < 2) {
    batch.sources.forEach(unbatch);
    batch.sources = [];
    return;
  }
  const mesh = mergeGroup(root, batch.sources);
  if (!mesh) throw new Error(defineSourceText("Batched spatial geometry could not be rebuilt"));
  batch.mesh = mesh;
}

/** The nearest batched root at or above `target`, if it was ever batched. */
function batchedRootOf(target: THREE.Object3D): THREE.Object3D | null {
  let candidate: THREE.Object3D | null = target;
  while (candidate) {
    if (batchRegistry.has(candidate)) return candidate;
    candidate = candidate.parent;
  }
  return null;
}

/**
 * Hand every batched mesh at or below `targets` back as real geometry, so a
 * caller that moves those nodes moves what the viewer sees. Takes the whole set
 * at once because each affected batch has to be re-merged, and doing that per
 * node would re-merge the same batch once per articulated joint.
 */
export function restoreBatchedMeshes(
  targets: readonly THREE.Object3D[],
): number {
  const wantedByRoot = new Map<THREE.Object3D, Set<THREE.Object3D>>();
  targets.forEach((target) => {
    const root = batchedRootOf(target);
    if (!root) return;
    const wanted = wantedByRoot.get(root) ?? new Set<THREE.Object3D>();
    target.traverse((object) => {
      if (object.userData[BATCHED_SOURCE_KEY] === true) wanted.add(object);
    });
    wantedByRoot.set(root, wanted);
  });

  let restored = 0;
  wantedByRoot.forEach((wanted, root) => {
    const batches = batchRegistry.get(root);
    if (!batches || wanted.size === 0) return;
    batches.forEach((batch) => {
      const affected = batch.sources.filter((source) => wanted.has(source));
      if (affected.length === 0) return;
      affected.forEach(unbatch);
      restored += affected.length;
      batch.sources = batch.sources.filter((source) => !wanted.has(source));
      rebuild(root, batch);
    });
    const active = batches.filter((batch) => batch.sources.length > 0);
    if (active.length > 0) batchRegistry.set(root, active);
    else batchRegistry.delete(root);
  });
  return restored;
}
