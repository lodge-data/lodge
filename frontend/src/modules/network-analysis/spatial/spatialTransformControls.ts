import * as THREE from "three";
import { TransformControls } from "three/addons/controls/TransformControls.js";
import type { OrbitControls } from "three/addons/controls/OrbitControls.js";

import type { SpatialEditTool, SpatialPlacementUpdate } from "./spatialCanvasTypes";

/**
 * Direct manipulation of a governed placement. The gizmo reports edits in the
 * entity's own terms — position, orientation and, for box geometry, the
 * dimensions its authored size is scaled against — so callers never deal with
 * three.js transforms.
 */
export function createSpatialTransformControls({
  camera,
  domElement,
  controls,
  editTool,
  onEditStart,
  onEditCommit,
  onEditPlacement,
  invalidate,
}: {
  camera: THREE.PerspectiveCamera;
  domElement: HTMLElement;
  controls: OrbitControls;
  editTool: SpatialEditTool;
  onEditStart: () => void;
  onEditCommit: () => void;
  onEditPlacement: (entityId: string, edit: SpatialPlacementUpdate) => void;
  invalidate: (shadows?: boolean) => void;
}): TransformControls {
  const transform = new TransformControls(camera, domElement);
  transform.setMode(editTool);
  transform.setSpace(editTool === "translate" ? "world" : "local");
  transform.addEventListener("mouseDown", onEditStart);
  transform.addEventListener("mouseUp", onEditCommit);
  transform.addEventListener("dragging-changed", (event) => {
    controls.enabled = !event.value;
  });
  transform.addEventListener("objectChange", () => {
    const object = transform.object;
    const entityId = object?.userData.entityId as string | undefined;
    if (!object || !entityId) return;
    invalidate(true);
    const base = object.userData.baseDimensions as
      [number, number, number] | undefined;
    onEditPlacement(entityId, {
      position: object.position.toArray() as [number, number, number],
      orientation_degrees: [
        object.rotation.x,
        object.rotation.y,
        object.rotation.z,
      ].map(THREE.MathUtils.radToDeg) as [number, number, number],
      dimensions_m: base
        ? [
            base[0] * object.scale.x,
            base[1] * object.scale.y,
            base[2] * object.scale.z,
          ]
        : undefined,
    });
  });
  return transform;
}
