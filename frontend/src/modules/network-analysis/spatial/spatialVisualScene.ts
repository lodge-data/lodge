import * as THREE from "three";

import type { SpatialVisualState } from "./spatialVisualOutcome";
import { disposeObject } from "./spatialThreeScene";
import { restoreBatchedMeshes } from "./spatialMeshBatching";

interface BaseNodePose {
  position: [number, number, number];
  quaternion: [number, number, number, number];
  scale: [number, number, number];
  orientationCalibration: [number, number, number, number];
}

const BASE_POSE_KEY = "lodgeArticulationBasePose";

export function applyArticulatedVisualState(
  entityObjects: ReadonlyMap<string, THREE.Object3D>,
  state: SpatialVisualState | null,
): string[] {
  entityObjects.forEach(resetArticulatedNodes);
  if (!state) return [];
  const unresolved: string[] = [];
  state.articulations.forEach((articulation) => {
    const entity = entityObjects.get(articulation.entity_id);
    if (!entity) {
      unresolved.push(articulation.entity_id);
      return;
    }
    const contentRoot = gltfContentRoot(entity);
    const resolved = articulation.nodes
      .map((trajectory) => ({
        trajectory,
        node: resolveVisualNode(contentRoot ?? entity, trajectory.node_path),
      }))
      .sort(
        (left, right) =>
          left.trajectory.node_path.length - right.trajectory.node_path.length,
      );
    // An articulated node has to own the geometry it moves, so take the whole
    // set back out of any merged batch before base poses are captured.
    restoreBatchedMeshes(
      resolved.flatMap(({ node }) => (node ? [node] : [])),
    );
    entity.updateWorldMatrix(true, true);
    const prepared = resolved.flatMap(({ trajectory, node }) => {
      const sample = trajectory.samples[0];
      const reference = trajectory.reference_sample ?? sample;
      if (
        !node ||
        !sample?.orientation_quaternion_xyzw ||
        !reference?.orientation_quaternion_xyzw
      ) {
        unresolved.push(
          `${articulation.entity_id}:${trajectory.node_path.join("/")}`,
        );
        return [];
      }
      if (!node.userData[BASE_POSE_KEY]) {
        const originalInEntity = entity.matrixWorld
          .clone()
          .invert()
          .multiply(node.matrixWorld);
        const originalOrientation = new THREE.Quaternion();
        originalInEntity.decompose(
          new THREE.Vector3(),
          originalOrientation,
          new THREE.Vector3(),
        );
        const referenceOrientation = new THREE.Quaternion(
          ...reference.orientation_quaternion_xyzw,
        );
        node.userData[BASE_POSE_KEY] = {
          position: node.position.toArray(),
          quaternion: node.quaternion.toArray(),
          scale: node.scale.toArray(),
          orientationCalibration: referenceOrientation
            .invert()
            .multiply(originalOrientation)
            .toArray(),
        } satisfies BaseNodePose;
      }
      return [
        {
          node,
          position: sample.position_m,
          orientation: sample.orientation_quaternion_xyzw,
        },
      ];
    });
    prepared.forEach(({ node, position, orientation }) => {
      const base = node.userData[BASE_POSE_KEY] as BaseNodePose;
      const desiredInEntity = poseMatrix(
        position,
        new THREE.Quaternion(...orientation)
          .multiply(new THREE.Quaternion(...base.orientationCalibration))
          .toArray(),
      );
      entity.updateWorldMatrix(true, false);
      node.parent?.updateWorldMatrix(true, false);
      const desiredWorld = entity.matrixWorld.clone().multiply(desiredInEntity);
      const local = node.parent
        ? node.parent.matrixWorld.clone().invert().multiply(desiredWorld)
        : desiredWorld;
      local.decompose(node.position, node.quaternion, node.scale);
      node.scale.fromArray(base.scale);
      node.updateMatrix();
      node.updateMatrixWorld(true);
    });
  });
  return unresolved;
}

function poseMatrix(
  position: [number, number, number],
  orientation: [number, number, number, number],
): THREE.Matrix4 {
  return new THREE.Matrix4().compose(
    new THREE.Vector3(...position),
    new THREE.Quaternion(...orientation),
    new THREE.Vector3(1, 1, 1),
  );
}

function gltfContentRoot(root: THREE.Object3D): THREE.Object3D | null {
  return (
    root.children.find(
      (child) => child.userData.lodgeGltfContentRoot === true,
    ) ?? null
  );
}

export function replaceSpatialVisualOverlay(
  world: THREE.Group,
  current: THREE.Group | null,
  state: SpatialVisualState | null,
): THREE.Group | null {
  if (current) {
    world.remove(current);
    disposeObject(current);
  }
  if (
    !state ||
    (state.sensor_views.length === 0 && state.contacts.length === 0)
  )
    return null;
  const overlay = new THREE.Group();
  overlay.name = "Lodge spatial visual evidence";
  state.sensor_views.forEach(
    ({ observer_entity_id: entityId, local_forward_xyz: forward, sample }) =>
      overlay.add(sensorFrustum(entityId, forward, sample)),
  );
  state.contacts.forEach((contact) => overlay.add(contactMarker(contact)));
  world.add(overlay);
  return overlay;
}

function resetArticulatedNodes(root: THREE.Object3D) {
  root.traverse((node) => {
    const base = node.userData[BASE_POSE_KEY] as BaseNodePose | undefined;
    if (!base) return;
    node.position.fromArray(base.position);
    node.quaternion.fromArray(base.quaternion);
    node.scale.fromArray(base.scale);
    node.updateMatrix();
  });
  root.updateMatrixWorld(true);
}

function resolveVisualNode(
  root: THREE.Object3D,
  nodePath: readonly string[],
): THREE.Object3D | null {
  let current: THREE.Object3D = root;
  for (const segment of nodePath) {
    const next = current.children.find((child) => child.name === segment);
    if (!next) return null;
    current = next;
  }
  return current;
}

function sensorFrustum(
  entityId: string,
  localForward: [number, number, number],
  sample: SpatialVisualState["sensor_views"][number]["sample"],
): THREE.LineSegments {
  const halfWidth =
    Math.tan(
      THREE.MathUtils.degToRad(sample.horizontal_field_of_view_degrees / 2),
    ) * sample.range_m;
  const halfHeight =
    Math.tan(
      THREE.MathUtils.degToRad(sample.vertical_field_of_view_degrees / 2),
    ) * sample.range_m;
  const origin = new THREE.Vector3();
  const forward = new THREE.Vector3(...localForward).normalize();
  const upCandidate =
    Math.abs(forward.z) < 0.95
      ? new THREE.Vector3(0, 0, 1)
      : new THREE.Vector3(0, 1, 0);
  const right = new THREE.Vector3()
    .crossVectors(forward, upCandidate)
    .normalize();
  const up = new THREE.Vector3().crossVectors(right, forward).normalize();
  const center = forward.multiplyScalar(sample.range_m);
  const corners = [
    center
      .clone()
      .addScaledVector(right, -halfWidth)
      .addScaledVector(up, -halfHeight),
    center
      .clone()
      .addScaledVector(right, halfWidth)
      .addScaledVector(up, -halfHeight),
    center
      .clone()
      .addScaledVector(right, halfWidth)
      .addScaledVector(up, halfHeight),
    center
      .clone()
      .addScaledVector(right, -halfWidth)
      .addScaledVector(up, halfHeight),
  ];
  const points: THREE.Vector3[] = [];
  corners.forEach((corner) => points.push(origin, corner));
  corners.forEach((corner, index) =>
    points.push(corner, corners[(index + 1) % 4]!),
  );
  const frustum = new THREE.LineSegments(
    new THREE.BufferGeometry().setFromPoints(points),
    new THREE.LineBasicMaterial({
      color: "#22d3ee",
      transparent: true,
      opacity: 0.72,
      depthTest: false,
    }),
  );
  frustum.position.fromArray(sample.position_m);
  frustum.quaternion.fromArray(sample.orientation_quaternion_xyzw);
  frustum.userData.entityId = entityId;
  frustum.renderOrder = 12;
  return frustum;
}

function contactMarker(
  contact: SpatialVisualState["contacts"][number],
): THREE.Group {
  const color = {
    collision: "#fb7185",
    contact: "#f59e0b",
    grasp: "#34d399",
    proximity: "#a78bfa",
  }[contact.kind];
  const marker = new THREE.Group();
  marker.position.fromArray(contact.position_m);
  marker.userData.entityId = contact.entity_ids[0];
  marker.add(
    new THREE.Mesh(
      new THREE.SphereGeometry(
        Math.min(
          0.09,
          0.025 + Math.sqrt(contact.impulse_newton_seconds ?? 0) * 0.01,
        ),
        16,
        10,
      ),
      new THREE.MeshStandardMaterial({
        color,
        emissive: color,
        emissiveIntensity: 0.7,
      }),
    ),
  );
  if (contact.normal_xyz) {
    marker.add(
      new THREE.ArrowHelper(
        new THREE.Vector3(...contact.normal_xyz),
        new THREE.Vector3(),
        0.18,
        color,
        0.05,
        0.025,
      ),
    );
  }
  return marker;
}
