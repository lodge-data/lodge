import * as THREE from "three";

import type { SpatialOutcomeTrajectory } from "./spatialOutcome";

const FALLBACK_DIRECTION = new THREE.Vector3(0.7, -0.7, 1);
const CANDIDATE_DIRECTIONS = [
  new THREE.Vector3(0.7, -0.7, 1),
  new THREE.Vector3(-0.7, -0.7, 1),
  new THREE.Vector3(-0.7, 0.7, 1),
  new THREE.Vector3(0.7, 0.7, 1),
  new THREE.Vector3(0, -1, 1.15),
  new THREE.Vector3(-1, 0, 1.15),
  new THREE.Vector3(0, 1, 1.15),
  new THREE.Vector3(1, 0, 1.15),
] as const;

export function chooseTaskCameraDirection({
  bounds,
  entityObjects,
  facility,
  trajectories,
}: {
  bounds: THREE.Box3;
  entityObjects: ReadonlyMap<string, THREE.Object3D>;
  facility: THREE.Object3D | null;
  trajectories: readonly SpatialOutcomeTrajectory[];
}): THREE.Vector3 {
  if (!facility || bounds.isEmpty()) return FALLBACK_DIRECTION.clone();
  facility.updateMatrixWorld(true);
  const center = bounds.getCenter(new THREE.Vector3());
  const radius = Math.max(bounds.getSize(new THREE.Vector3()).length() * 0.65, 1.5);
  const targets = taskSightlineTargets(entityObjects, trajectories);
  if (!targets.length) return FALLBACK_DIRECTION.clone();
  const raycaster = new THREE.Raycaster();
  const candidates = taskCameraCandidates(trajectories);
  let best = candidates[0]!;
  let bestVisible = -1;
  candidates.forEach((direction) => {
    const camera = center.clone().add(direction.clone().multiplyScalar(radius));
    const visible = targets.filter((target) =>
      sightlineIsClear(raycaster, facility, camera, target),
    ).length;
    if (visible > bestVisible) {
      best = direction;
      bestVisible = visible;
    }
  });
  return best.clone();
}

function taskCameraCandidates(
  trajectories: readonly SpatialOutcomeTrajectory[],
): readonly THREE.Vector3[] {
  const primary = trajectories[0];
  const first = primary?.samples[0];
  const last = primary?.samples[primary.samples.length - 1];
  if (!first || !last) return CANDIDATE_DIRECTIONS;
  const path = new THREE.Vector3(...last.position_m).sub(
    new THREE.Vector3(...first.position_m),
  );
  path.z = 0;
  if (path.lengthSq() < 0.01) return CANDIDATE_DIRECTIONS;
  path.normalize();
  const perpendicular = new THREE.Vector3(-path.y, path.x, 0);
  return [
    path.clone().negate().setZ(0.9),
    path.clone().setZ(0.9),
    perpendicular.clone().setZ(1),
    perpendicular.clone().negate().setZ(1),
    ...CANDIDATE_DIRECTIONS,
  ];
}

function taskSightlineTargets(
  entityObjects: ReadonlyMap<string, THREE.Object3D>,
  trajectories: readonly SpatialOutcomeTrajectory[],
): THREE.Vector3[] {
  return trajectories.flatMap((trajectory) => {
    const subject = entityObjects.get(trajectory.entity_id);
    const subjectHeight = subject
      ? new THREE.Box3().setFromObject(subject, true).getSize(new THREE.Vector3()).z
      : 0;
    const eyeHeight = Math.max(subjectHeight * 0.55, 0.8);
    const samples = trajectory.samples;
    const indexes = [...new Set([0, Math.floor(samples.length / 2), samples.length - 1])];
    return indexes.map((index) => {
      const point = new THREE.Vector3(...samples[index]!.position_m);
      point.z += eyeHeight;
      return point;
    });
  });
}

function sightlineIsClear(
  raycaster: THREE.Raycaster,
  facility: THREE.Object3D,
  camera: THREE.Vector3,
  target: THREE.Vector3,
): boolean {
  const direction = target.clone().sub(camera);
  const distance = direction.length();
  raycaster.set(camera, direction.normalize());
  raycaster.far = Math.max(distance - 0.35, 0);
  return raycaster.intersectObject(facility, true).length === 0;
}
