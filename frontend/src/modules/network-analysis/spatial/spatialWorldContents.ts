import * as THREE from "three";
import type { OrbitControls } from "three/addons/controls/OrbitControls.js";

import type { SpatialDisplayMode, SpatialTrajectoryGroup } from "./spatialCanvasTypes";
import type { SpatialComparison } from "./spatialComparison";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import type { SpatialOutcomeTrajectory } from "./spatialOutcome";
import type { SpatialDependencyLink } from "./spatialDependencies";
import { applySpatialDependencyScene } from "./spatialDependencies";
import { loadSpatialPlacementObjects } from "./spatialPlacementLoading";
import { registerEmbeddedSpatialEntities } from "./spatialEmbeddedEntities";
import {
  disposeObject,
  fitCamera,
  trajectoryFocusBounds,
  trajectoryLine,
  visibleWorldBounds,
} from "./spatialThreeScene";
import { chooseTaskCameraDirection } from "./spatialTaskCamera";

/**
 * Everything in the scene that belongs to the current placement set, as opposed
 * to the renderer and the facility asset, which outlive it. Keeping the two
 * apart is what stops a placement change from re-downloading a facility GLB
 * that can run to tens of megabytes.
 */
export interface SpatialWorldContents {
  objects: THREE.Object3D[];
  /** Entity ids this set put in the shared map, so only these are taken back. */
  entityIds: string[];
}

export interface PopulateSpatialWorldOptions {
  world: THREE.Group;
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  entityObjects: Map<string, THREE.Object3D>;
  facility: THREE.Object3D | null;
  placements: readonly SpatialEntityPlacement[];
  comparison: SpatialComparison | null;
  displayMode: SpatialDisplayMode;
  selectedEntityId: string | null;
  dependencyLinks: readonly SpatialDependencyLink[];
  trajectories: readonly SpatialOutcomeTrajectory[];
  trajectoryGroups: readonly SpatialTrajectoryGroup[];
  restoredCamera: { position: [number, number, number]; target: [number, number, number] } | null;
  cameraWasChanged: () => boolean;
  signal: AbortSignal;
  fetchBytes: (url: string, signal: AbortSignal) => Promise<ArrayBuffer>;
  invalidate: (shadows?: boolean) => void;
  captureCamera: () => void;
  applyVisualState: (world: THREE.Group, entityObjects: Map<string, THREE.Object3D>) => void;
  attachTransform: (selected: THREE.Object3D | null) => void;
}

/**
 * Remove the previous placement set from the scene. The facility and anything
 * the renderer owns are left alone, so only what actually changed is rebuilt.
 */
export function clearSpatialWorldContents(
  world: THREE.Group,
  entityObjects: Map<string, THREE.Object3D>,
  contents: SpatialWorldContents | null,
): void {
  if (!contents) return;
  contents.objects.forEach((object) => {
    world.remove(object);
    disposeObject(object);
  });
  contents.entityIds.forEach((entityId) => entityObjects.delete(entityId));
  contents.objects = [];
  contents.entityIds = [];
}

/**
 * Rebuild the scene's placement set in place. Returns what was added so the
 * next rebuild can take exactly this much back out again.
 */
export async function populateSpatialWorld(
  options: PopulateSpatialWorldOptions,
): Promise<SpatialWorldContents> {
  const {
    world,
    camera,
    controls,
    entityObjects,
    facility,
    placements,
    comparison,
    displayMode,
    selectedEntityId,
    dependencyLinks,
    trajectories,
    trajectoryGroups,
    restoredCamera,
    cameraWasChanged,
    signal,
    fetchBytes,
    invalidate,
    captureCamera,
    applyVisualState,
    attachTransform,
  } = options;

  // The facility registers itself once when it loads, and a rebuild must not
  // disturb it: walking a 35,000-node assembly on every placement change is
  // exactly the kind of repeated work this split exists to remove.
  const objects: THREE.Object3D[] = [];
  const entityIds: string[] = [];
  const registerPlacement = (object: THREE.Object3D, entityId: string) => {
    const before = entityObjects.size;
    registerEmbeddedSpatialEntities(entityObjects, object, entityId);
    if (entityObjects.size !== before || entityObjects.get(entityId) === object)
      entityIds.push(entityId);
    object.traverse((child) => {
      const embedded = child.userData.entityId as string | undefined;
      if (embedded && embedded !== entityId && entityObjects.get(embedded) === child)
        entityIds.push(embedded);
    });
  };
  const progressivelyFit = restoredCamera === null;
  await loadSpatialPlacementObjects({
    placements,
    baseline: comparison?.baseline,
    selectedEntityId,
    displayMode,
    signal,
    fetchBytes,
    onObject: ({ object, placement, baseline }) => {
      world.add(object);
      objects.push(object);
      if (!baseline) registerPlacement(object, placement.entity_id);
      invalidate(true);
      if (
        progressivelyFit &&
        !cameraWasChanged() &&
        trajectories.length === 0 &&
        trajectoryGroups.length === 0
      ) {
        fitCamera(camera, controls, visibleWorldBounds(world));
      }
    },
  });
  if (signal.aborted) return { objects, entityIds };

  trajectories.forEach((trajectory) => {
    const line = trajectoryLine(trajectory);
    world.add(line);
    objects.push(line);
  });
  trajectoryGroups.forEach((group) =>
    group.trajectories.forEach((trajectory) => {
      const line = trajectoryLine(trajectory, group.color);
      world.add(line);
      objects.push(line);
    }),
  );

  applyVisualState(world, entityObjects);
  applySpatialDependencyScene(entityObjects, world, selectedEntityId, dependencyLinks);
  invalidate(true);
  attachTransform(selectedEntityId ? (entityObjects.get(selectedEntityId) ?? null) : null);

  const taskBounds = trajectoryFocusBounds(
    entityObjects,
    trajectories,
    ...trajectoryGroups.map((group) => group.trajectories),
  );
  if (!taskBounds.isEmpty()) {
    fitCamera(
      camera,
      controls,
      taskBounds,
      chooseTaskCameraDirection({ bounds: taskBounds, entityObjects, facility, trajectories }),
    );
    captureCamera();
  } else if (restoredCamera) {
    camera.position.set(...restoredCamera.position);
    controls.target.set(...restoredCamera.target);
    controls.update();
  } else {
    fitCamera(camera, controls, visibleWorldBounds(world));
    captureCamera();
  }
  return { objects, entityIds };
}
