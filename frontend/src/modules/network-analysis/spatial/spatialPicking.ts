import * as THREE from "three";

import { visibleWorldObjects } from "./spatialThreeScene";

function spatialEntityId(object: THREE.Object3D): string | null {
  let candidate: THREE.Object3D | null = object;
  while (candidate) {
    const entityId = candidate.userData.entityId;
    if (typeof entityId === "string" && entityId.trim()) return entityId;
    candidate = candidate.parent;
  }
  return null;
}

export function preferredSpatialEntityId(
  intersections: readonly THREE.Intersection[],
  facilityEntityId: string,
): string | null {
  let fallback: string | null = null;
  for (const intersection of intersections) {
    const entityId = spatialEntityId(intersection.object);
    if (!entityId) continue;
    fallback ??= entityId;
    if (entityId !== facilityEntityId) return entityId;
  }
  return fallback;
}

export function bindSpatialPicking({
  camera,
  renderer,
  world,
  facilityEntityId,
  onSelect,
}: {
  camera: THREE.PerspectiveCamera;
  renderer: THREE.WebGLRenderer;
  world: THREE.Group;
  facilityEntityId: string;
  onSelect: (entityId: string | null, anchor: { x: number; y: number }) => void;
}): () => void {
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  let down: [number, number] | null = null;
  const pointerDown = (event: PointerEvent) => {
    down = [event.clientX, event.clientY];
  };
  const pointerUp = (event: PointerEvent) => {
    if (
      !down ||
      Math.hypot(event.clientX - down[0], event.clientY - down[1]) > 4
    )
      return;
    const rect = renderer.domElement.getBoundingClientRect();
    pointer.set(
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      -((event.clientY - rect.top) / rect.height) * 2 + 1,
    );
    raycaster.setFromCamera(pointer, camera);
    const intersections = raycaster.intersectObjects(
      visibleWorldObjects(world),
      true,
    );
    onSelect(preferredSpatialEntityId(intersections, facilityEntityId), {
      x: event.clientX,
      y: event.clientY,
    });
  };
  renderer.domElement.addEventListener("pointerdown", pointerDown);
  renderer.domElement.addEventListener("pointerup", pointerUp);
  return () => {
    renderer.domElement.removeEventListener("pointerdown", pointerDown);
    renderer.domElement.removeEventListener("pointerup", pointerUp);
  };
}
